"""逐步重放（对照模式）：按战报顺序逐条推进引擎。

每条精灵出手：先让各规则模块预测（只用此前同步得到的状态，不读后续记录），再按战报执行
（技能、伤害目标、判定、实际伤害都取自战报），比较后把生命、灵盾、气势和队列同步回战报值。
结果是诊断，不是独立预测。设计见 docs/superpowers/specs/2026-10-02-battle-replay-design.md。
"""
import copy
import os
from collections import Counter

from aoqi_client.protocol import explain_execute_code

from . import miracle as miracle_rules
# 精灵试用的白板精英（战报 raceId；外观为御界次元·龙尊）：常量只在引擎侧定义一份
from .engine import REPEAT_PREFIX, WHITEBOARD_RACES, Engine
from .model import uid_of
from .plugins import TRANSFORM_STATUS
from .status import REPORT_BUFF_IDS, Status

CHECKS = (("queue_init", "队列初始化"), ("first_side", "先手方"), ("turn_side", "回合交替"),
          ("regular_actor", "常规出手者"), ("skill_choice", "技能选择"), ("target", "选目标"),
          ("damage_single", "伤害（单目标）"), ("damage_multi", "伤害（多目标）"),
          # 保留报告项：ashp 是死字段（客户端从不读取）、协议也没有灵盾终值，不能据此判断伤害是否被截断。
          ("damage_lower", "伤害下限（截断样本）"),
          # 带随机增伤（星神诛敌不息等）的样本按中值预测永远对不上，另计「实际值落在区间内」
          ("damage_range", "伤害区间（随机增伤）"), ("vigour", "气势"),
          ("extra_action", "额外出手"), ("shield", "灵盾获得"), ("block_power", "格挡判定"),
          ("dodge", "闪避判定"), ("immune", "免疫判定"),
          ("psychic_soul", "通灵之魂"), ("psychic_trigger", "通灵触发"),
          # 观察同步是「按战报同步元数据」，不是预测，因此永远不进一致率（规格 C2 / T08）：
          # checked/matched 恒为 0，事件单独记在 replay 结果的 observation_sync 里。
          ("observation_sync", "观察同步（不计入一致率）"))
MAX_DIFFS = 500                                  # 每个检查模块最多保存的差异条数（查看器要能列出全部）
# 变身状态名（引擎的 [变身]）；身份观察的对账不再只看这个状态，见 _reconcile_identity_observations
MORPH_STATUS = "变身"
# 变化记录里会改身份／技能／属性的类型：t=1（transform）与 t=6（transform_attr）。
# t=3/5 只让已有单位登场，不改身份（2026-10-10 客户端调研 2.3 / 2.10）。
IDENTITY_CHANGE_TYPES = (1, 6)


class _Check(object):
    def __init__(self, key, name):
        self.key, self.name = key, name
        self.checked, self.matched, self.skipped, self.diffs = 0, 0, {}, []

    def skip(self, reason):
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def check(self, ok, ctx, expected, predicted, **extra):
        self.checked += 1
        if ok:
            self.matched += 1
        elif len(self.diffs) < MAX_DIFFS:
            self.diffs.append(dict(ctx, expected=expected, predicted=predicted, **extra))

    def result(self):
        return {"key": self.key, "name": self.name, "checked": self.checked, "matched": self.matched,
                "skipped": dict(self.skipped), "differences": list(self.diffs)}


class _ReportOnlyUnits(object):
    """B9：战报 cts 外单位（输入 sources.unknown_report_units 已登记）的聚合登记表。

    这些单位只出现在战报的 trl[] 里、开场快照与输入里都没有（battle_report 把它们登记成
    battle["unknown_report_units"]，inputs 原样透传到 sources.unknown_report_units）。
    重放**不装配**它们：不借别人的面板、不猜种族，也不让它们进队列。遇到它们的同步、伤害段、
    身份变化时只在这里聚合计数——不写逐条「不在输入中，跳过同步」噪声，也不进 unexplained
    与任何一致率的分子/分母。

    **未登记**的未知 uid 仍由调用方写诊断（note 返回 False），防止把真缺口一起藏掉。
    """

    CHANNELS = {"sync": "生命/气势同步", "damage": "伤害段", "identity": "身份/属性变化观察"}

    def __init__(self, entries=None):
        self.entries = {}
        for item in entries or []:
            if not isinstance(item, dict):
                continue
            uid = item.get("uid")
            if not uid or str(uid) in self.entries:
                continue
            self.entries[str(uid)] = copy.deepcopy(item)
        self.seen = {}

    def note(self, uid, channel, record=None, detail=None):
        """登记一次遇到「已登记的 cts 外单位」；uid 未登记时返回 False（调用方照旧写诊断）。"""
        if uid not in self.entries:
            return False
        item = self.seen.setdefault(uid, {"count": 0, "channels": {}, "records": [], "details": []})
        item["count"] += 1
        item["channels"][channel] = item["channels"].get(channel, 0) + 1
        if isinstance(record, int) and not isinstance(record, bool) and record not in item["records"]:
            item["records"].append(record)
        if detail is not None and len(item["details"]) < 20:
            item["details"].append(detail)
        return True

    def result(self):
        """汇总字段：注册了但一条都没遇上的单位也列出来（times_seen=0），便于核对登记是否有效。"""
        out = []
        for uid in sorted(self.entries, key=_uid_sort_key):
            meta = self.entries[uid]
            item = self.seen.get(uid) or {"count": 0, "channels": {}, "records": [], "details": []}
            out.append({
                "uid": uid, "team_id": meta.get("team_id"), "fighter_id": meta.get("fighter_id"),
                "times_seen": item["count"],
                "channels": {self.CHANNELS.get(k, k): v for k, v in sorted(item["channels"].items())},
                "records_seen": sorted(item["records"]),
                # 登记来源（战报侧）的元数据：出现记录、归类、hp 采样，全部照抄不推断
                "registered_records": meta.get("records") or [],
                "reason": (meta.get("suspected_kind") or meta.get("reason")
                           or meta.get("note") or "未登记原因"),
                "hp_always_zero": meta.get("hp_always_zero"),
                "hp_samples": (meta.get("hp_samples") or [])[:10],
                "kinds": meta.get("kinds") or [],
                "representer_buff_ids": meta.get("representer_buff_ids") or [],
                "execute_buffer_ids": meta.get("execute_buffer_ids") or [],
                "details": item["details"],
                # 红线：这些单位不进 unexplained、也不进任何一致率
                "counted_in_unexplained": False, "counted_in_consistency": False,
                "note": "战报 cts 外单位：重放不装配、不猜面板；同步/伤害/身份观察只聚合登记",
            })
        return out


def _uid_sort_key(uid):
    """uid 排序键：先队伍号再单位号，非数字部分按字符串（兼容 "2:5" 这类占位）。"""
    team, _, fighter = str(uid).partition(":")
    try:
        return (0, int(team), int(fighter), str(uid))
    except (TypeError, ValueError):
        return (1, str(team), 0, str(uid))


def _uid(team, fighter_id):
    """战报单位 → uid；队伍 id 不是 0/1 时返回带原值的占位，交给「不在输入中」的诊断处理。"""
    if team in (0, 1) and not isinstance(team, bool):
        return uid_of(team, fighter_id)
    return "%s:%s" % (team, fighter_id)


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _observed_random_up(rng, actual):
    """从预测区间与真机值反解本次实际生效的随机增伤（只读观测，不参与任何判定）。

    区间是「随机增伤取下界 / 上界各算一次」的两端，同一条乘区链对随机增伤线性可分，
    故 rand = (actual - low) / (high - low) 的归一化位置（0 = 下界，1 = 上界）。
    区间缺失、上下界相等或真机值缺失时返回 None（无法反解）。
    """
    if not rng or len(rng) != 2 or actual is None:
        return None
    low, high = rng
    if high == low:
        return None
    try:
        return round((actual - low) / float(high - low), 6)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _sum_num(v):
    """把逗号分隔的数值逐项相加；缺失或任一项无效时返回 None。"""
    if v is None or v == "":
        return None
    try:
        return sum(float(part.strip()) for part in str(v).split(","))
    except (TypeError, ValueError):
        return None


def _num_parts(v):
    """把逗号分隔数值解析为列表；缺失字段由调用方按 0 补齐。"""
    if v is None or v == "":
        return []
    return [(_num(part.strip()) or 0) for part in str(v).split(",")]


def _queues(rec):
    """queue_after → {阵营: [uid]}；缺字段或队伍对应未知时返回 None。"""
    qa = rec.get("queue_after")
    if not qa:
        return None
    out = {}
    for side in qa:
        if side.get("team_id") not in (0, 1):
            return None
        out[side["team_id"]] = [uid_of(side["team_id"], f) for f in side.get("fighter_ids") or []]
    if set(out) != {0, 1}:
        return None
    return out


def _sync(eng, uid, numbers, diagnostics, where, report_only=None, record=None):
    if uid not in eng.units:
        # B9：战报 cts 外单位（输入已登记）→ 只聚合登记，不写逐条噪声诊断；未登记的未知 uid 照旧写
        if report_only is not None and report_only.note(
                uid, "sync", record=record,
                detail={"record": record, "reported_hp": _num(numbers.get("ahp")),
                        "reported_vigour": _num(numbers.get("avg"))}):
            return
        diagnostics.append("%s：单位 %s 不在输入中，跳过同步" % (where, uid))
        return
    hp = _num(numbers.get("ahp"))
    relation = eng.units[uid].spec.get("relation") or {}
    if relation.get("kind") in ("异灵", "神使") and hp == 0 and eng.units[uid].alive:
        # 战报把同格附属单位（异灵、神使）列在目标列表里时生命记为 0，不是死亡；
        # 它们自己出手的记录里生命是真实值（trial-34-zx6855 异灵；E 系列第 2 轮 R5：e5 #10/#26/#40/#48
        # 的 6862 是 7078 的神使，被误判死亡后整条连携出手被跳过，收魂少算）。
        hp = None
    # **灵盾不同步**（2026-11-01 落地，原 G1 / 实测见
    # docs/research/2026-11-01-ashp与灵盾同步-影响面实测.md）：
    # 战报里没有灵盾终值——`ashp` 是客户端从不读取的死字段
    # （I:battle/data/SkillNumResult.as:163 只赋值、全库没有 finalSp getter），
    # 而灵盾只在开战读一次（FighterInfo.as:116-119），之后只由 bb_shps/ab_shps/att_shps/sb_shps 增量变化。
    # 此前传 shield=ashp 等价「每条记录末尾把引擎盾清零」：95 场里多死 48 次、多掉 10.0 亿血、
    # 少 11 次灵盾获得，压低了 11 场 33 条检查（合计 −97 个一致项）。
    # 现在保留引擎自己按规则累加的盾（实测合计 +97 个一致项、0 个模块变差）。
    eng.sync_unit(uid, hp=hp, vigour=_num(numbers.get("avg")))


def _sync_targets(eng, rec, diagnostics, where, report_only=None):
    for t in rec.get("targets") or []:
        if t.get("kind", "fighter") != "fighter":
            continue
        _sync(eng, _uid(t["team_id"], t["fighter_id"]), (t.get("raw") or {}).get("tn") or {},
              diagnostics, where, report_only=report_only, record=rec.get("index"))


def _hit_flags(target):
    """战报受击目标（trl[] 一层）的判定标记：isse 攻击生效、ishit 命中、isIm 免疫。不在 tn 里。"""
    raw = target.get("raw") or {}
    return raw.get("isse"), raw.get("ishit"), raw.get("isIm")


def _reported_dodge(target):
    """isse 真且 ishit 假记为闪避，免疫目标也可能同时闪避。"""
    isse, ishit, _immune = _hit_flags(target)
    return target.get("kind", "fighter") == "fighter" and isse is True and ishit is False


def _hits(rec, eng, diagnostics, where, report_only=None):
    out = []
    for t in rec.get("targets") or []:
        if t.get("kind", "fighter") != "fighter":
            continue
        tn = (t.get("raw") or {}).get("tn") or {}
        has_damage = "att_hps" in tn or "att_shps" in tn
        isse, ishit, immune = _hit_flags(t)
        dodged = _reported_dodge(t)
        if isse is not True or not (has_damage or ishit is False or immune is True):
            continue
        uid = _uid(t["team_id"], t["fighter_id"])
        if uid not in eng.units:
            # B9：已登记的 cts 外单位只聚合（不进伤害样本，也不影响一致率）
            if report_only is not None and report_only.note(
                    uid, "damage", record=rec.get("index"),
                    detail={"record": rec.get("index"),
                            "reported_hp": _num(tn.get("ahp")),
                            "reported_damage": tn.get("att_hps")}):
                continue
            diagnostics.append("%s：伤害目标 %s 不在输入中，这段伤害不执行" % (where, uid))
            continue
        hp_damage = _num_parts(tn.get("att_hps"))
        shield_damage = _num_parts(tn.get("att_shps"))
        count = 1 if not has_damage else max(len(hp_damage), len(shield_damage))
        if not has_damage:
            if dodged and immune is True:
                reason = "免疫且闪避"
            elif dodged:
                reason = "闪避"
            else:
                reason = "免疫"
            diagnostics.append("%s：目标 %s 的%s未提供伤害段，按1段处理（多段段数未知）" % (
                where, uid, reason))
        killed = _num(tn.get("ahp")) == 0
        segments = []
        for i in range(count):
            hp_value = hp_damage[i] if i < len(hp_damage) else 0
            shield_value = shield_damage[i] if i < len(shield_damage) else 0
            segments.append({"value": 0 if not has_damage else int(round(-(hp_value + shield_value))),
                             "critical": bool(t.get("critical")), "block": bool(t.get("block")),
                             "dodge": bool(dodged and not has_damage),
                             "immune_reported": _hit_flags(t)[2] if isinstance(_hit_flags(t)[2], bool) else None,
                             "segment_index": i + 1,
                             "capped": None, "killed": killed and i == count - 1})
        out.append({"uid": uid, "value": sum(segment["value"] for segment in segments),
                    "segments": segments, "critical": bool(t.get("critical")),
                    "block": bool(t.get("block")), "killed": killed})
    return out


def _reported_hit_count(rec):
    """统计战报中有直接伤害字段的精灵目标，不受输入里是否存在该单位影响。"""
    count = 0
    for t in rec.get("targets") or []:
        if t.get("kind", "fighter") != "fighter":
            continue
        tn = (t.get("raw") or {}).get("tn") or {}
        if "att_hps" in tn or "att_shps" in tn:
            count += 1
    return count


def _died(rec, actor):
    dead = set()
    cn = (rec.get("raw") or {}).get("cn") or {}
    if _num(cn.get("ahp")) == 0:
        dead.add(actor)
    for t in rec.get("targets") or []:
        if t.get("kind", "fighter") == "fighter" and _num(((t.get("raw") or {}).get("tn") or {}).get("ahp")) == 0:
            dead.add(_uid(t["team_id"], t["fighter_id"]))
    return dead


def _identity_changes(rec):
    """本条记录里的身份／技能／属性变化（t=1 与 t=6），按出现顺序返回规范化记录。"""
    out = []
    for change in rec.get("changes") or []:
        raw = change.get("raw") or {}
        if raw.get("t") not in IDENTITY_CHANGE_TYPES:
            continue
        out.append({"path": change.get("path"), "kind": change.get("kind"),
                    "normalized": change.get("normalized") or {}, "raw": raw,
                    "type": raw.get("t"), "subject": change.get("subject")})
    return out


def _explain_ses(rec, table):
    """ses 的解释：战报检查里已解释过就沿用，否则用传入的 SkillExecuteXML 快照现算。

    没有快照、没有 ses 字段都只保留原值并写明原因，不猜含义（规格 D1）。
    """
    raw = rec.get("raw") if isinstance(rec.get("raw"), dict) else {}
    # 明确提供的小表可补齐旧的缺表解释，也可替换历史快照的解释。
    if isinstance(table, dict) and ("ses" in raw or rec.get("execute_code") is not None):
        return explain_execute_code(raw.get("ses") if "ses" in raw else rec.get("execute_code"), table)
    explained = rec.get("skill_execute")
    if isinstance(explained, dict):
        return dict(explained)
    if "ses" not in raw:
        return {"code": None, "name": None, "effect_id": None, "type": None, "type_name": None,
                "legal": None, "known": False,
                "source": "本条记录没有 ses 字段：只保留原值，不猜含义"}
    return explain_execute_code(raw.get("ses"), table)


def _note_ses_mismatch(rec, where, diagnostics, skipped_action):
    """B8：战报的 ses（服务器执行返回码，-1 = 这次技能没成功执行）与引擎自己「拦没拦」对不上时如实写诊断。

    只写诊断、不改任何预测：引擎没拦就按引擎自身结果结算，气势与伤害差异照常计入 checks；
    引擎多拦了也照实记一条（战报 ses=1 说明真机是正常结算的）。**绝不拿 ses 反推预测结果**
    （11-25-13-22 record 28：战报 ses=-1、引擎未拦截 ⇒ 气势 130 vs 0 如实记差异）。
    """
    raw = rec.get("raw") if isinstance(rec.get("raw"), dict) else {}
    ses = raw.get("ses") if "ses" in raw else rec.get("execute_code")
    if not isinstance(ses, int) or isinstance(ses, bool):
        return
    if ses != 1 and not skipped_action:
        diagnostics.append("%s：战报 ses=%d（技能未成功执行），引擎没有拦截，按引擎自身结果结算并如实计差异"
                           % (where, ses))
    elif ses == 1 and skipped_action:
        diagnostics.append("%s：战报 ses=1（技能正常执行），引擎按无法行动拦截，本次拦截属引擎误判"
                           % where)


def _is_player_layer(target):
    """玩家层目标（`prl[]`）：代表记录的玩家层资源条，不是精灵。

    官方 `I:battle/data/RoundResult.as:76-86`：普通目标的 `trl[]` 与玩家层目标的 `prl[]`
    是两套数组；玩家层路径里 `isIm/ishit` 不参与表现（`I:battle/data/SkillResult.as:38`）。

    判据只看 `kind == "representer"`：
    - `kind == "fighter"` 却缺 `fighter_id` 的目标是**残缺的精灵目标**（`battle_report` 已记诊断），
      不能当玩家层从判定分母里静默剔除，也不能标成玩家层；
    - 真旧产物（没有 `kind` 字段）才回退旧判据「缺 fighter_id 且带队伍号」。
    """
    kind = target.get("kind")
    if kind == "representer":
        return True
    if kind is None:
        return target.get("fighter_id") is None and target.get("team_id") is not None
    return False


def _target_label(target):
    """目标显示名：精灵用 uid（`0:1`），玩家层用「队伍 N 玩家层」，不再拼 `0:None`。"""
    if _is_player_layer(target):
        return "队伍 %s 玩家层" % target.get("team_id")
    if target.get("fighter_id") is None:
        # 残缺的精灵目标：照实写缺 fighter_id，不冒充玩家层，也不拼 0:None
        return "队伍 %s 目标（缺 fighter_id）" % target.get("team_id")
    return _uid(target.get("team_id"), target.get("fighter_id"))


def _dimensions(rec):
    """isse / ishit / isIm / ses 并列展示：它们是不同维度，不合成「攻击成功/必定失败」。"""
    targets = []
    for target in rec.get("targets") or []:
        raw = target.get("raw") or {}
        targets.append({"uid": _target_label(target),
                        "role": "目标", "kind": target.get("kind", "fighter"),
                        "isse": raw.get("isse"), "ishit": raw.get("ishit"), "isIm": raw.get("isIm")})
    return {"targets": targets, "ses": rec.get("execute_code"),
            "note": "isse（是否真正受击）、ishit（是否命中）、isIm（是否免疫）、ses（服务器执行返回码）"
                    "是不同维度，不合成「攻击成功/必定失败」的结论"}



def _apply_identity_observation(eng, rec, ledger, diagnostics, where, phase=1, report_only=None):
    """把 t=1/t=6 的观察元数据同步到重放侧，并记录与引擎变身／形态事件的对照。

    重放侧分两层（2026-11-25 B7）：

    - **安全状态同步**：引擎此刻的 `race`/属性与观察不一致时，按战报把身份补上
      （`Engine.sync_identity`，日志带 `synced=True`），让后续的属性克制与伤害用变身后的身份；
      这只补状态，**不**调 `begin_morph`／`end_morph`，也不改技能子句与持续时间（规格 C2）。
    - **引擎已执行判定**：整场结束后 `_reconcile_identity_observations` 按「单位 + 目标身份 +
      记录窗口」把观察和引擎自己写的 `变身`／`属性变化` 事件配对，配上才标 `engine_morph=True`。
      因此「引擎已建模的变身」与「重放观察同步」始终分开，不虚报。

    没有预测能力的项目记为「未验证」，单独进 observation ledger，不进任何一致率；
    同一个 (单位, 变化, 时机) 只记一次，重复记录幂等。
    """
    for change in _identity_changes(rec):
        normalized = change["normalized"]
        if normalized.get("timing") != phase:
            continue
        subject = change.get("subject")
        role, subject_note = None, None
        if subject is None:  # 兼容旧检查结果：按数值记录所属路径定位，不能统一当施放者。
            targets = [t for t in rec.get("targets") or []
                       if t.get("path") and (change.get("path") or "").startswith(t["path"] + "/tn/")]
            subject = targets[0] if len(targets) == 1 else (rec.get("source") or {})
            if len(targets) == 1:
                role = "目标"
                subject_note = "旧检查结果没有 subject：按数值路径定位到唯一目标（%s）" % subject.get("path")
            elif len(targets) > 1:
                subject = {}
                role = None
                subject_note = ("旧检查结果没有 subject，且有多条目标记录的路径匹配，主人不唯一，"
                                "只登记未定位观察；可按 path 与 record 定位原始记录")
            else:
                role = "来源"
                subject_note = "旧检查结果没有 subject：未匹配到目标路径，按施放者记录"
            subject = dict(subject, role=role, role_field="cn" if role == "来源" else "tn",
                           uid=_uid(subject.get("team_id"), subject.get("fighter_id")))
        else:
            role = subject.get("role")
        uid = _uid(subject.get("team_id"), subject.get("fighter_id"))
        entry_subject = {"role": role, "role_field": subject.get("role_field"),
                         "team_id": subject.get("team_id"), "fighter_id": subject.get("fighter_id"),
                         "uid": uid, "target_uid": subject.get("uid")}
        # changeset 不是全场唯一事件号；只能在同一行动内对相同 payload 去重（未知单位同样幂等）。
        key = (rec.get("index"), uid, change["type"], phase, repr(sorted(change["raw"].items())))
        if key in ledger["seen"]:
            ledger["duplicate_skipped"] += 1
            continue
        ledger["seen"].add(key)
        if uid not in eng.units:
            report_only_unit = (report_only is not None and report_only.note(
                uid, "identity", record=rec.get("index"),
                detail={"record": rec.get("index"), "path": change.get("path"),
                        "kind": change["kind"], "type": change["type"]}))
            if not report_only_unit:
                diagnostics.append("%s：变化记录 %s 的单位 %s 不在输入中，未同步观察（单位号 %r / 队伍号 %r）"
                                   % (where, change.get("path"), uid, subject.get("fighter_id"),
                                      subject.get("team_id")))
            ledger["events"].append({
                "record": rec.get("index"), "path": change.get("path"), "unit": uid,
                "role": role, "role_field": subject.get("role_field"),
                "team_id": subject.get("team_id"), "fighter_id": subject.get("fighter_id"),
                "subject": dict(entry_subject),
                "type": change["type"], "kind": change["kind"],
                "timing": normalized.get("timing"), "timing_name": normalized.get("timing_name"),
                "timing_confirmed": normalized.get("timing") is not None,
                "before": None, "after": None, "engine_morph": False,
                "prediction_supported": False, "report_only": report_only_unit,
                "unit_note": ("B9 已登记的 cts 外单位：只登记观察与原始 path/record，不同步、不驱动引擎"
                              if report_only_unit else
                              "单位不在输入中：只登记观察与原始 path/record，不同步、不驱动引擎"),
                "note": "观察同步：协议记录的变身／属性变化；不由它触发引擎变身钩子，不计入一致率"})
            ledger["counts"][change["kind"]] = ledger["counts"].get(change["kind"], 0) + 1
            continue
        unit = eng.units.get(uid)
        timing = normalized.get("timing")
        observed_race, observed_element = _identity_observed(change)
        # 安全状态同步：延到**本条记录处理完**再补（`_flush_identity_sync`）。先让引擎自己的机制
        # （通灵形态、[变身契约]、龙形态、克制变色）在同一条记录里把身份改掉，再按战报纠正差异——
        # 这样「引擎已建模的变身」不会被同步提前占掉，`engine_morph` 才有机会为真。
        synced = False
        sync_detail = None
        pending = None
        if unit is not None and timing is not None:
            if observed_element is not None and change["type"] == 6:
                # 属性是**技能期间**的身份（战报 `o=1` 的 ca 就是这一手的属性）：立刻同步，
                # 后续的属性克制与伤害才用对的值。
                synced = eng.sync_identity(uid, element=observed_element)
                if synced and getattr(eng, "identity_syncs", None):
                    detail = eng.identity_syncs[-1]
                    sync_detail = {"before": detail["before"], "after": detail["after"]}
                    diagnostics.append("第 %s 条记录：%s 的属性观察与引擎不一致，已按战报安全同步（%s → %s）"
                                       % (rec.get("index"), uid, detail["before"].get("element"),
                                          detail["after"].get("element")))
            if observed_race is not None or (observed_element is not None and change["type"] == 1):
                # 种族（变身）延到本条记录处理完之后：先让引擎自己的通灵形态/契约/龙形态写事件。
                pending = {"race_id": observed_race, "element": observed_element
                           if change["type"] == 1 else None}
        entry = {"record": rec.get("index"), "path": change.get("path"), "unit": uid,
                 "type": change["type"], "kind": change["kind"],
                 "role": role, "role_field": subject.get("role_field"),
                 "team_id": subject.get("team_id"), "fighter_id": subject.get("fighter_id"),
                 "subject": dict(entry_subject),
                 "timing": timing, "timing_name": normalized.get("timing_name"),
                 "timing_confirmed": timing is not None,
                 # engine_morph 由整场结束后的 _reconcile_identity_observations 判定：
                 # 引擎自己写过同单位、同目标身份、同记录窗口的变身／属性变化事件才为 True。
                 "engine_morph": None,
                 "observed_race_id": observed_race, "observed_element": observed_element,
                 "synced": synced, "sync_detail": sync_detail,
                 "race_id": normalized.get("race_id"),
                 "face_id": normalized.get("face_id"),
                 "normal_skill_id": normalized.get("normal_skill_id"),
                 "effective_super_skill_id": normalized.get("effective_super_skill_id"),
                 "race_type_ids": normalized.get("race_type_ids"),
                 # 协议给了 cr/cf/cn/cu/ca，但引擎的变身机制不是由它驱动的：没有预测能力
                 "prediction_supported": False,
                 "note": "观察同步：协议记录的变身／属性变化；身份不一致时按战报安全同步，不计入一致率"}
        if subject_note:
            entry["subject_note"] = subject_note
            diagnostics.append("%s：%s 变化记录 %s 的%s（path %s）"
                               % (where, change["kind"], change.get("path"), subject_note,
                                  change.get("path")))
        for problem in normalized.get("diagnostics") or []:
            entry.setdefault("diagnostics", []).append(problem)
            diagnostics.append("%s：%s 变化记录 %s" % (where, change["kind"], problem))
        if timing is None:
            entry["timing_note"] = "o 缺失或未知：时机按未确认处理，不默认成技能前"
            diagnostics.append("%s：%s 变化记录没有可确认的时机（o 缺失或未知）" % (where, change["kind"]))
        states = ledger.setdefault("states", {})
        state = states.setdefault(uid, dict(unit.spec.get("observation") or {}, race_id=unit.spec.get("race_id")))
        entry["before"] = dict(state)
        if timing is not None:
            if change["type"] == 1:
                state.setdefault("trans_from_race_id", state.get("race_id"))
                for field in ("race_id", "face_id", "normal_skill_id", "effective_super_skill_id"):
                    if normalized.get(field) is not None:
                        state[field] = normalized[field]
            if "ca" in change["raw"]:
                state["race_type_ids"] = list(normalized.get("race_type_ids") or [])
        entry["after"] = dict(state)
        if pending is not None:
            entry["sync_pending"] = pending
            ledger.setdefault("pending_sync", []).append(entry)
        ledger["events"].append(entry)
        ledger["counts"][change["kind"]] = ledger["counts"].get(change["kind"], 0) + 1



def _identity_observed(change):
    """一条身份变化观察 → (目标种族, 目标属性)。属性取 `race_type_ids` 唯一一项时；其余为 None。"""
    normalized = change.get("normalized") or {}
    race_id = normalized.get("race_id") if change.get("type") == 1 else None
    elements = normalized.get("race_type_ids")
    # 战报的 `ca`（race_type_ids）是整数，引擎的 `unit.element` 与克制表都用字符串（"27"），
    # 必须归一，否则克制表查不到该行，倍率会静默变成 1.0（把属性克制整体抹掉）。
    element = str(elements[0]) if isinstance(elements, list) and len(elements) == 1 else None
    return race_id, element


def _identity_change_index(eng):
    """引擎日志 → {unit: {"race": [(record, race_id, event)], "element": [(record, element, event)]}}。

    只收**引擎自己执行**的身份变化：
    - `变身` 事件：`race_id` 直接给出的（龙形态、通灵形态、契约变身）或 `source_unit` 来源单位的当前种族；
    - `效果`/`属性变化` 事件。
    重放侧的安全同步（`Engine.sync_identity`）不写日志、只记 `identity_syncs`，因此不会混进来。
    """
    index = {}
    for event in eng.log:
        if event.get("synced"):
            continue
        kind, value = None, None
        if event.get("type") == "变身":
            kind, value = "race", event.get("race_id")
            if value is None:
                source = eng.units.get(event.get("source_unit"))
                value = source.spec.get("race_id") if source is not None else None
        elif event.get("type") == "效果" and event.get("effect") == "属性变化":
            kind, value = "element", event.get("to")
        if kind is None or value is None:
            continue
        slot = index.setdefault(event.get("unit"), {"race": [], "element": []})
        slot[kind].append((event.get("record"), value, event))
    return index


def _flush_identity_sync(eng, ledger, diagnostics=None):
    """把一条记录里攒下的身份安全同步落下去（记录处理完之后调用）。

    先让引擎自己的变身/属性变化机制跑完，再按战报观察补差异：引擎已经改对的条目 `synced` 为假
    （`engine_morph` 有机会为真），只有引擎没跟上的才真正同步、并标 `synced=True`。
    """
    pending = ledger.get("pending_sync") or []
    if not pending:
        return
    for entry in pending:
        want = entry.get("sync_pending") or {}
        uid = entry.get("unit")
        if uid not in eng.units:
            entry["synced"] = False
            continue
        entry["synced"] = eng.sync_identity(uid, race_id=want.get("race_id"),
                                            element=want.get("element"))
        if entry["synced"]:
            detail = eng.identity_syncs[-1] if getattr(eng, "identity_syncs", None) else None
            if detail is not None:
                entry["sync_detail"] = {"before": detail["before"], "after": detail["after"]}
            if diagnostics is not None:
                diagnostics.append("第 %s 条记录：%s 的%s观察与引擎身份不一致，已按战报安全同步（%s → %s）"
                                   % (entry.get("record"), uid, entry.get("kind"),
                                      entry.get("sync_detail", {}).get("before"),
                                      entry.get("sync_detail", {}).get("after")))
    ledger["pending_sync"] = []


IDENTITY_MATCH_WINDOW = 2
# 种族（t=1）的配对窗口放宽：龙形态在「第 2、3 个大回合开始」的**代表事件**触发，
# 而引擎的重放在该大回合第一条**技能**记录才 begin_round（11-25-13-22：观察记录 46/47、
# 引擎事件记录 51，差 5 条）。属性变化仍用 2 条。
IDENTITY_RACE_WINDOW = 6


def _identity_event_key(event):
    """引擎事件的去重键：优先 `seq`（日志自增号），没有时退回对象 id。"""
    seq = event.get("seq") if isinstance(event, dict) else None
    return seq if seq is not None else id(event)


def _reconcile_identity_observations(eng, ledger, diagnostics, window=IDENTITY_MATCH_WINDOW):
    """整场结束后把身份变化观察与引擎自己的变身／属性变化事件配对（B7）。

    配对口径：同一单位 + 目标身份（种族 / 属性）相同 + 记录号相差不超过 `window`；取最近的一条。
    `window=2` 覆盖两类已知的时点差：
    - 龙形态在「第 2、3 个大回合开始」触发，引擎的重放在该大回合第一条**技能**记录才 `begin_round`，
      而战报的 transform 是回合开始代表事件（11-25-13-22 记录 46/47 vs 引擎记录 51）；
    - 契约变身是「出手后」获得状态、下一条记录出手时才切身份（记录 16 观察 vs 记录 17 引擎事件）。

    配上的标 `engine_morph=True`（引擎**真的执行了**同一变身），配不上的保持 False 并保留
    `synced`（按战报安全同步了身份，但没有对应机制）。这不改变一致率——观察同步永远不计分。
    """
    index = _identity_change_index(eng)
    matched, unpredicted = [], []
    # 同一条引擎事件（`seq`）最多配对给一条观察：战报里 `t=1` 与 `t=6`、或相邻记录的身份变化可能
    # 指向引擎的同一次变身，重复配对会把「已建模」的条数虚增。
    used_seqs = set()
    for entry in ledger["events"]:
        kind = "race" if entry.get("type") == 1 else "element"
        expected = entry.get("observed_race_id") if kind == "race" else entry.get("observed_element")
        record = entry.get("record")
        entry["engine_morph"] = False
        if expected is None or record is None:
            entry["note"] = ("观察同步：这条没有可对账的身份值（只有技能/外观字段）"
                            if expected is None else entry.get("note"))
            continue
        limit = IDENTITY_RACE_WINDOW if kind == "race" else window
        candidates = [item for item in index.get(entry.get("unit"), {}).get(kind, [])
                      if isinstance(item[0], int) and abs(item[0] - record) <= limit
                      and item[1] == expected
                      and _identity_event_key(item[2]) not in used_seqs]
        if not candidates:
            entry["engine_event"] = None
            # 没有引擎事件时再分两种：同步补上的（引擎没跟上）与身份本来就一致的（引擎没执行机制，
            # 但状态已经是对的）。两种都不虚报 engine_morph，只在 `state_matched` 里如实区分。
            entry["state_matched"] = not entry.get("synced")
            entry["note"] = ("观察同步：引擎没有对应身份变化，已按战报安全同步（engine_morph=False）"
                             if entry.get("synced") else
                             "观察同步：身份本来就一致、引擎未执行机制（engine_morph=False，state_matched=True）")
            unpredicted.append(entry)
            continue
        candidates.sort(key=lambda item: (abs(item[0] - record), item[0]))
        record_no, value, event = candidates[0]
        used_seqs.add(_identity_event_key(event))
        entry["engine_morph"] = True
        entry["state_matched"] = True
        entry["engine_event"] = {"seq": event.get("seq"), "record": record_no, "type": event.get("type"),
                                 "source": event.get("source"), "race_id": event.get("race_id"),
                                 "to": event.get("to"), "delta_records": record_no - record}
        entry["note"] = ("观察同步：引擎已执行同一变身（%s，记录差 %+d）"
                         % (event.get("source") or event.get("type"), record_no - record))
        matched.append(entry)
    ledger["engine_morph_matched"] = matched
    ledger["unpredicted"] = unpredicted
    if matched:
        diagnostics.append("观察同步：身份变化 %d/%d 条与引擎变身／属性变化事件一对一配对"
                           "（race_window=%d / element_window=%d）"
                           % (len(matched), len(matched) + len(unpredicted),
                              IDENTITY_RACE_WINDOW, window))


def _observation_result(ledger):
    """观察同步的独立结果：不计入一致率的证据（checked/matched 恒为 0）。"""
    return {"events": list(ledger["events"]), "counts": dict(ledger["counts"]),
            "duplicate_skipped": ledger["duplicate_skipped"],
            "engine_morph_matched": len(ledger["engine_morph_matched"]),
            "unpredicted": len(ledger["unpredicted"]),
            "prediction_supported": False, "states": dict(ledger.get("states") or {}),
            "note": "按战报同步的观察元数据；没有预测能力的项记为未验证，不增加任何一致项"}


def _display_buff_groups(groups, role_default):
    """显示串解析结果 → 结构化诊断用的精简副本（原值、显示类型、buffId、其余段、目标 UID、path）。"""
    out = []
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        out.append({
            "field": group.get("field"), "path": group.get("path"),
            "role": group.get("role") or role_default, "role_field": group.get("role_field"),
            "target_uid": group.get("target_uid"),
            "items": [{"raw": item.get("raw"), "path": item.get("path"),
                       "display_type": item.get("display_type"),
                       "display_type_name": item.get("display_type_name"),
                       "display_type_known": item.get("display_type_known"),
                       "buff_id": item.get("buff_id"), "rest": item.get("rest"),
                       "target_uid": item.get("target_uid")}
                      for item in group.get("items") or [] if isinstance(item, dict)]})
    return out


def _actor_bd_no_action(rec, actor):
    """本条技能记录结算前（bd）显示出的无法行动状态名列表（灵力枷锁 40099）。

    真机空放时枷锁只在 bd 出现、ad 清除，引擎侧若没有该状态（来源未建模）就漏拦。
    只认来源（cn）与行动者本人（tn）两处、phase=结算前、display_type=1（出现）的条目，
    且 buffId 必须在 REPORT_BUFF_IDS 名册里登记为「灵力枷锁」/「无法行动」，不按名字猜。"""
    names = []
    groups = list(rec.get("display_buffs") or [])
    for target in rec.get("targets") or []:
        if not isinstance(target, dict):
            continue
        if _uid(target.get("team_id"), target.get("fighter_id")) == actor:
            groups += list(target.get("display_buffs") or [])
    wanted = {bid: name for name, bid in REPORT_BUFF_IDS.items()
              if name in ("灵力枷锁", "无法行动")}
    for group in groups:
        if not isinstance(group, dict) or group.get("phase") != "结算前":
            continue
        if group.get("target_uid") not in (None, actor):
            continue
        for item in group.get("items") or []:
            if not isinstance(item, dict) or item.get("display_type") != 1:
                continue
            name = wanted.get(item.get("buff_id"))
            if name and name not in names:
                names.append(name)
    return names


def _report_status_gains(rec):
    """一条记录「结算后」出现的状态获得 → {显示串 buffId: [引擎 uid, …]}（重放按战报同步随机选人）。

    只看来源与各目标 `display_buffs` 里 `phase == "结算后"`、`display_type == 1`（出现）的条目：
    出手者自己获得的状态记在来源（cn）的显示串里，队友获得的状态记在目标（tn）的显示串里
    （规格 2.3；依据 big-1d-ares 战报里的 [连携储备]，buffId 40165）。
    """
    gains = {}
    source = rec.get("source") or {}
    source_uid = (_uid(source.get("team_id"), source.get("fighter_id"))
                  if source.get("team_id") is not None and source.get("fighter_id") is not None
                  else None)

    def collect(groups, default_uid):
        for group in groups or []:
            if not isinstance(group, dict) or group.get("phase") != "结算后":
                continue
            uid = group.get("target_uid") or default_uid
            if uid is None:
                continue
            for item in group.get("items") or []:
                if not isinstance(item, dict) or item.get("display_type") != 1:
                    continue
                buff_id = item.get("buff_id")
                if buff_id is None:
                    continue
                uids = gains.setdefault(buff_id, [])
                if uid not in uids:
                    uids.append(uid)

    collect(rec.get("display_buffs"), source_uid)
    for target in rec.get("targets") or []:
        if not isinstance(target, dict):
            continue
        collect(target.get("display_buffs"),
                _uid(target.get("team_id"), target.get("fighter_id")))
    return gains


def _record_attack(rec):
    """从战报映射记录提取结构化 attack 与旁观者计数。"""
    source = rec.get("source") or {}
    team_id = source.get("team_id")
    fighter_id = source.get("fighter_id")
    if rec.get("kind") == "representer_event":
        actor = None
    else:
        actor = _uid(team_id, fighter_id) if (fighter_id is not None and team_id is not None) else None

    actor_vigour = []
    src_att = source.get("attack") or {}
    for s in src_att.get("segments") or []:
        if s.get("vigour") is not None:
            actor_vigour.append(s["vigour"])

    actor_final = {"hp": source.get("reported_hp"), "vigour": source.get("reported_vigour")}

    attack_targets = []
    bystanders = 0

    for t in rec.get("targets") or []:
        if not isinstance(t, dict):
            continue
        tgt_att = t.get("attack")
        is_effect = t.get("effect") is True
        has_att_fields = bool(tgt_att and (tgt_att.get("segments") or tgt_att.get("counter") or tgt_att.get("raw")))

        if not is_effect and not has_att_fields:
            bystanders += 1
            continue

        team = t.get("team_id")
        fid = t.get("fighter_id")
        if t.get("kind") == "representer" or (fid is None and team is not None):
            uid = "队伍 %s 玩家层" % team
        elif team is not None and fid is not None:
            uid = _uid(team, fid)
        else:
            uid = "未确认目标"

        hit_val = t.get("hit")
        flags = {
            "effect": t.get("effect"),
            "hit": hit_val,
            "critical": t.get("critical"),
            "block": t.get("block"),
            "immunity": t.get("immunity"),
            "counter": t.get("counter"),
        }
        dodge = bool(is_effect and hit_val is False)

        segments = tgt_att.get("segments") or [] if tgt_att else []
        counter = tgt_att.get("counter") or [] if tgt_att else []

        hps = [s["hp"] for s in segments if s.get("hp") is not None]
        shps = [s["shield"] for s in segments if s.get("shield") is not None]
        total_hp = sum(hps) if hps else 0
        total_shield = sum(shps) if shps else 0

        final_hp = t.get("reported_hp") if t.get("reported_hp") is not None else (tgt_att.get("final_hp") if tgt_att else None)
        final_vg = t.get("reported_vigour") if t.get("reported_vigour") is not None else (tgt_att.get("final_vigour") if tgt_att else None)
        killed = bool(final_hp == 0)

        attack_targets.append({
            "uid": uid,
            "flags": flags,
            "dodge": dodge,
            "segments": segments,
            "counter": counter,
            "total_hp": total_hp,
            "total_shield": total_shield,
            "final_hp": final_hp,
            "final_vigour": final_vg,
            "killed": killed,
            "path": t.get("path"),
            "notes": list(tgt_att.get("notes") or []) if tgt_att else [],
            # 原始 att_*/sb_* 字段值，供详情面板对照
            "raw": dict(tgt_att.get("raw") or {}) if tgt_att else {},
        })

    if not attack_targets and not actor_vigour and not src_att:
        return None

    return {
        "actor": actor,
        "actor_vigour": actor_vigour,
        "actor_final": actor_final,
        "targets": attack_targets,
        "bystanders": bystanders,
    }


def _collect_record_changesets(rec):
    """提取一条记录中所有带批次号的项（显示串、数值效果、rl 变化记录），按（阶段, 批次）排序归并。"""
    phase_rank = {"结算前": 0, "结算后": 1, "阶段未知": 2}
    batched_items = []
    unbatched = []
    seen_batch_ids = set()
    duplicate_flag = False

    # 1. 来源的主体与效果
    source = rec.get("source") or {}
    source_team = source.get("team_id")
    source_fighter = source.get("fighter_id")
    if source_fighter is not None and source_team is not None:
        source_subj = "%s:%s" % (source_team, source_fighter)
    elif source_team is not None:
        source_subj = "队伍 %s" % source_team
    else:
        source_subj = "来源未确认"

    for group in rec.get("display_buffs") or []:
        phase = group.get("phase") or "阶段未知"
        for item in group.get("items") or []:
            cs = item.get("changeset")
            event_type = ("状态出现" if item.get("display_type") == 1 else
                          "状态清除" if item.get("display_type") == 0 else
                          ("未知显示类型 %s" % item.get("display_type")))
            event = {
                "type": event_type, "subject": source_subj,
                "buff_id": item.get("buff_id"), "value": None,
                "raw": item.get("raw"), "path": item.get("path"),
            }
            if cs is not None and isinstance(cs, int) and not isinstance(cs, bool) and cs >= 0:
                batched_items.append((phase, cs, event))
            else:
                unbatched.append(event)

    for eff in source.get("buffer_effects") or []:
        phase = eff.get("phase") or "阶段未知"
        event = {
            "type": eff.get("kind") or "数值效果", "subject": source_subj,
            "buff_id": eff.get("buff_id"), "value": eff.get("value"),
            "raw": eff.get("raw"), "path": eff.get("path"),
        }
        cs = eff.get("changeset")
        if cs is not None and isinstance(cs, int) and not isinstance(cs, bool) and cs >= 0:
            batched_items.append((phase, cs, event))
        else:
            unbatched.append(event)

    # 2. 目标的主体与效果（按目标容器遍历，代表事件目标判定为玩家层）
    for target in rec.get("targets") or []:
        team_id = target.get("team_id")
        # 主体名与「判定维度」用同一个函数（t8 M2）：同一目标在两处必须同名，
        # 否则「kind=fighter 却缺 fighter_id」的目标会在维度里叫「目标（缺 fighter_id）」、
        # 在批次列表里叫「玩家层」，读诊断的人会以为是两个单位。
        if _is_player_layer(target) or team_id is not None:
            target_subj = _target_label(target)
        else:
            target_subj = "目标未确认"

        for group in target.get("display_buffs") or []:
            phase = group.get("phase") or "阶段未知"
            for item in group.get("items") or []:
                cs = item.get("changeset")
                event_type = ("状态出现" if item.get("display_type") == 1 else
                              "状态清除" if item.get("display_type") == 0 else
                              ("未知显示类型 %s" % item.get("display_type")))
                event = {
                    "type": event_type, "subject": target_subj,
                    "buff_id": item.get("buff_id"), "value": None,
                    "raw": item.get("raw"), "path": item.get("path"),
                }
                if cs is not None and isinstance(cs, int) and not isinstance(cs, bool) and cs >= 0:
                    batched_items.append((phase, cs, event))
                else:
                    unbatched.append(event)

        for eff in target.get("buffer_effects") or []:
            phase = eff.get("phase") or "阶段未知"
            event = {
                "type": eff.get("kind") or "数值效果", "subject": target_subj,
                "buff_id": eff.get("buff_id"), "value": eff.get("value"),
                "raw": eff.get("raw"), "path": eff.get("path"),
            }
            cs = eff.get("changeset")
            if cs is not None and isinstance(cs, int) and not isinstance(cs, bool) and cs >= 0:
                batched_items.append((phase, cs, event))
            else:
                unbatched.append(event)

    # 3. 变化记录（cn/tn.rl[]）
    for change in rec.get("changes") or []:
        norm = change.get("normalized") or {}
        raw_change = change.get("raw") or {}
        cs = norm.get("changeset") if norm.get("changeset") is not None else raw_change.get("changeset")
        timing = norm.get("timing") if norm.get("timing") is not None else raw_change.get("o")
        phase = "结算前" if timing == 1 else "结算后" if timing == 2 else "阶段未知"
        c_subj = change.get("subject") or {}
        # 变化记录的主体 dict 由 `aoqi_client/battle_report.py` 的 `_subject()` 产出，字段只有
        # role / role_field / team_id / fighter_id / player_id / uid——**没有 kind**。所以这里
        # 无法区分「玩家层」与「缺 fighter_id 的精灵目标」：按旧启发式（缺 fighter_id 且带队伍号
        # 就当玩家层）显示。这是有意与目标容器（`targets[]` 带 kind）走不同判据，不是漏读字段。
        if c_subj.get("uid"):
            subj = c_subj["uid"]
        elif c_subj.get("team_id") is not None and c_subj.get("fighter_id") is None:
            subj = "队伍 %s 玩家层" % c_subj["team_id"]
        elif c_subj.get("team_id") is not None and c_subj.get("fighter_id") is not None:
            subj = "%s:%s" % (c_subj["team_id"], c_subj["fighter_id"])
        else:
            subj = "未确认"

        t_val = norm.get("t") if norm.get("t") is not None else raw_change.get("t")
        event = {
            "type": "变化记录",
            "kind": change.get("kind"),
            "t": t_val,
            "subject": subj,
            "buff_id": None,
            "value": None,
            "raw": raw_change,
            "path": change.get("path"),
        }
        if t_val == 4:
            pbid = raw_change.get("pbid")
            prob = raw_change.get("prob")
            proa = raw_change.get("proa")
            vc = raw_change.get("vc")
            mp = raw_change.get("mp")
            event.update({
                "buff_id": pbid,
                "old": prob,
                "new": proa,
                "delta": vc,
                "max": mp,
                "consumed": (raw_change.get("isse") is True),
                "capped": False,
                "team_id": c_subj.get("team_id"),
            })
        if cs is not None and isinstance(cs, int) and not isinstance(cs, bool) and cs >= 0:
            batched_items.append((phase, cs, event))
        else:
            unbatched.append(event)

    # 按阶段排序（先结算前，后结算后，未知在末尾），阶段内批次升序
    batched_items.sort(key=lambda x: (phase_rank.get(x[0], 2), x[1]))
    groups = []
    current_key = None
    for phase, cs, ev in batched_items:
        key = (phase, cs)
        if key != current_key:
            current_key = key
            if cs in seen_batch_ids:
                duplicate_flag = True
            seen_batch_ids.add(cs)
            groups.append({"phase": phase, "changeset": cs, "events": [ev]})
        else:
            groups[-1]["events"].append(ev)

    notes = []
    if duplicate_flag:
        notes.append("批次号重复")
    return groups, unbatched, notes


def _dimensions_summary(rec):
    """判定维度汇总：**只统计精灵目标**，玩家层（`prl[]`）单列。

    官方证据（`I:battle/data/RoundResult.as:76-86`）：精灵目标在 `trl[]`、玩家层在 `prl[]`，
    是两套数组；玩家层没有「命中/受击/免疫」语义（`I:battle/data/SkillResult.as:38` 对
    `tci == null` 直接写代表角色常量）。把玩家层算进分母会让「受击 1/2」这类假离群出现。
    """
    all_targets = [t for t in rec.get("targets") or [] if isinstance(t, dict)]
    if not all_targets:
        return None
    targets = [t for t in all_targets if not _is_player_layer(t)]
    representer_total = len(all_targets) - len(targets)
    total = len(targets)
    counts = {dim: {True: 0, False: 0, None: 0} for dim in ("isse", "ishit", "isIm")}
    dim_map = {"isse": "effect", "ishit": "hit", "isIm": "immunity"}
    target_entries = []
    for t in targets:
        raw = t.get("raw") or {}
        t_dims = {}
        for dim, raw_key in [("isse", "isse"), ("ishit", "ishit"), ("isIm", "isIm")]:
            val = raw.get(raw_key, t.get(dim_map[dim]))
            val = True if val is True else (False if val is False else None)
            counts[dim][val] += 1
            t_dims[dim] = val
        t_dims["uid"] = _target_label(t)
        target_entries.append(t_dims)

    majority = {}
    for dim in ("isse", "ishit", "isIm"):
        # 没有精灵目标时不给「多数派」结论（三项计数都是 0，取任何一个都是臆断）
        majority[dim] = max([True, False, None], key=lambda v: counts[dim][v]) if total else None

    outliers = []
    for entry in target_entries:
        if any(entry[dim] != majority[dim] for dim in ("isse", "ishit", "isIm")):
            outliers.append({
                "uid": entry["uid"],
                "isse": entry["isse"],
                "ishit": entry["ishit"],
                "isIm": entry["isIm"],
            })

    return {
        "total": total,
        "counts": {
            dim: {"true": counts[dim][True], "false": counts[dim][False], "unobserved": counts[dim][None]}
            for dim in ("isse", "ishit", "isIm")
        },
        "majority": majority,
        "outliers": outliers[:5],
        "outliers_more": max(0, len(outliers) - 5),
        # 玩家层单列：它不参与受击/命中/免疫判定，只报条数（旧 replay.json 没有这个键）
        "representer_total": representer_total,
        "note": "判定维度只统计精灵目标（trl[]）；玩家层（prl[]）是另一套数组，没有受击/命中/免疫语义，"
                "单列条数、不计入分母（官方 RoundResult.as:76-86 / SkillResult.as:38）",
    }



def _fbs_fields(rec, raw):
    """`fbs`（常规队列开启）的显式标记 → (fbs_present, fbs_raw)；代表记录两项为 None。

    官方 `I:battle/data/RoundResult.as:44` 默认 `_bIsFromNormalQueue = false`，`:120-123`
    只有 `hasOwnProperty("fbs")` 时才覆盖 → **缺省（不写）= 额外出手**。这里只把「有没有写」
    显式记下来供诊断核对，判定仍只用 `regular`（= `fbs is True`）。
    """
    if rec.get("kind") != "skill":
        return None, None
    present = rec.get("fbs_present")
    if present is None:
        present = "fbs" in raw
    return bool(present), rec.get("fbs_raw", raw.get("fbs"))


def _ashp_counts(actions):
    """统计 `ashp` 的出现次数与非 0 次数 → (present, nonzero)。

    `ashp` 是客户端从不读取的死字段（`I:battle/data/SkillNumResult.as:163` 只赋值、没有 getter），
    不是灵盾余额；真实战报里 26996 项全为 0。重放的同步层仍拿它写灵盾（本次只标注、不改行为）。
    """
    present = nonzero = 0
    for rec in actions:
        if not isinstance(rec, dict):
            continue
        raw = rec.get("raw") if isinstance(rec.get("raw"), dict) else {}
        numbers = [raw.get("cn") if isinstance(raw.get("cn"), dict) else {}]
        for target in rec.get("targets") or []:
            if isinstance(target, dict):
                numbers.append((target.get("raw") or {}).get("tn") or {})
        for entry in numbers:
            if not isinstance(entry, dict) or "ashp" not in entry:
                continue
            present += 1
            value = _num(entry.get("ashp"))
            if value not in (None, 0):
                nonzero += 1
    return present, nonzero


def _protocol_fields(ashp_present, ashp_nonzero, unclassified):
    """协议字段口径块（A4）：把「死字段 / 同名不同义 / 缺段 / 缺省方向」写进产物而不只写在文档里。

    每条给 `status`（已确认 / 推断）方便前端分组；只有 ashp 一条带本场计数。
    """
    return [
        {"key": "ashp", "name": "灵盾终值（死字段）", "status": "已确认",
         "count": ashp_present, "nonzero": ashp_nonzero,
         "text": "客户端把 ashp 存进 SkillNumResult._nFinalSp，但全库没有 finalSp 读取点"
                 "（I:battle/data/SkillNumResult.as:163 赋值、:618 只有 finalHp/finalPower），"
                 "协议里也没有灵盾终值字段。**同步层已不使用它**（2026-11-01 起不再用 ashp 覆盖引擎灵盾，"
                 "实测见 docs/research/2026-11-01-ashp与灵盾同步-影响面实测.md）："
                 "本场 ashp 共 %d 项、非 0 共 %d 项" % (ashp_present, ashp_nonzero)},
        {"key": "pr", "name": "pr 同名不同义", "status": "已确认",
         "text": "fr[].pr 是换位结果对象（I:battle/data/BattleUnit.as:36），rl[].pr 是该方累计完整回合号"
                 "（I:battle/data/RoundResult.as:88,118）。本仓库只读 rl[].pr，并在 player_round_source 写明路径"},
        {"key": "display_changeset", "name": "显示串第 3 段是变化批次号", "status": "已确认",
         "text": "bd_bfs/ad_bfs 形如「显示类型_buffId_批次号」，客户端 sort(Array.NUMERIC) 后按数值升序逐批播放，"
                 "结算前/结算后各自独立；tn.rl[].changeset 参与同一批次划分。缺第 3 段时客户端会多出一个 0 号批次"
                 "（int(undefined)=0，推断），本仓库已容错成 changeset=None 并记 changeset_note"},
        {"key": "fbs", "name": "fbs 缺省 = 额外出手", "status": "已确认",
         "text": "官方默认 _bIsFromNormalQueue=false，只有 hasOwnProperty(\"fbs\") 才覆盖"
                 "（I:battle/data/RoundResult.as:44,120-123）→ 不写 fbs 就是额外出手；"
                 "本实现的 from_normal_queue 判定方向与之一致，诊断里另有 fbs_present 供核对"},
        {"key": "orrt", "name": "orrt 非 1 即代表记录", "status": "已确认",
         "text": "官方 orrt == 1 或缺失走普通记录，其余任何值都走代表记录（I:battle/data/RoundResult.as:52-59）；"
                 "本实现只认 2，其他值落进 unclassified 且只做同步。真实战报只出现过 1/2/缺失，当前无差异；"
                 "本场 unclassified 记录 %d 条" % unclassified},
        {"key": "si", "name": "si 是服务端原始技能号", "status": "推断",
         "text": "客户端会先按 ComboBuffsConfigXML 的「技能号→buff 列表→变体技能号」改写，再按 hasLastEffect "
                 "换成末段技能（B:battle/fighter/BattleFighter.as:119-127,146-149），所以战报 si 不一定等于界面显示的技能；"
                 "本仓库不解析该表，技能名一律按原始 si 显示"},
        {"key": "counter", "name": "反击是客户端现场合成的出手", "status": "已确认",
         "text": "服务端只给目标 tn 的 issb 与 sb_hps/sb_shps/sb_vgs；客户端仅在近身攻击链、生效目标恰好 1 个时，"
                 "用被攻击者当前普攻现造一条 RoundResult 播放（B:battle/command/attack/close/CounterCommand.as:41-60）。"
                 "引擎没有反击机制，诊断只标〔反击〕，不预测数值"},
        {"key": "shield", "name": "协议没有灵盾终值", "status": "已确认",
         "text": "灵盾只在开战读一次（I:battle/data/FighterInfo.as:116-119），之后只由 bb_shps/ab_shps/att_shps/sb_shps 变化；"
                 "因此诊断只显示灵盾的获得与吸收，不显示余额"},
    ]


def _has_new_mapping(actions):
    """出手记录是否已带新映射字段（来源或任一目标同时带 `buffer_effects` 和 `attack`）。"""
    for rec in actions:
        if not isinstance(rec, dict):
            continue
        source = rec.get("source") if isinstance(rec.get("source"), dict) else {}
        if "buffer_effects" in source and "attack" in source:
            return True
        for target in rec.get("targets") or []:
            if isinstance(target, dict) and "buffer_effects" in target and "attack" in target:
                return True
    return False


def _diagnostic_actions(battle, table=None):
    """协议诊断用的出手记录：旧版检查结果（缺批次号、阶段与数值效果）按原始战报重新映射。

    研究目录里保存的是当时的检查结果，「用当前代码重跑」会沿用它；只在诊断这一处现映射，
    不改重放预测用的 actions。原始 `or`/`fr` 缺失或映射失败时照旧用已有记录。
    """
    actions = battle.get("actions") or []
    if _has_new_mapping(actions):
        return actions
    raw = battle.get("raw")
    if not (isinstance(raw, dict) and "or" in raw and "fr" in raw):
        return actions
    try:
        from aoqi_client.battle_report import _mapped
        _fighters, fresh = _mapped(raw, battle.get("path") or "$", [],
                                   table if isinstance(table, dict) else None)
    except Exception:
        return actions
    if len(fresh) != len(actions):
        return actions
    return fresh


def protocol_diagnostics(battle, table=None, observation_events=None):
    """重放结果里的结构化协议诊断（独立于预测）：ses 解释、显示串解析、身份变化 before/after。

    这些全是战报观察：`prediction_supported` 恒为 False，不插进引擎 log（`foldState`/九宫格不会把它
    当成预测状态），也不计入任何一致率。缺字段、旧版战报 JSON 都只写「缺少…、只保留原值」。
    """
    by_record = {}
    for event in observation_events or []:
        if isinstance(event, dict):
            by_record.setdefault(event.get("record"), []).append(dict(event))
    counts = {"records": 0, "records_with_diagnostics": 0, "ses_present": 0, "ses_known": 0,
              "ses_unknown": 0, "ses_illegal": 0, "ses_missing_table": 0,
              "display_buff_items": 0, "identity_changes": 0, "identity_unknown_units": 0,
              # A4：死字段计数（ashp）与未识别的 orrt 取值条数
              "ashp_present": 0, "ashp_nonzero": 0, "records_unclassified": 0}
    psychics = psychic_events(battle)
    records = []
    actions = _diagnostic_actions(battle, table)
    ashp_present, ashp_nonzero = _ashp_counts(actions)
    counts["ashp_present"], counts["ashp_nonzero"] = ashp_present, ashp_nonzero
    for rec in actions:
        if not isinstance(rec, dict):
            continue
        raw = rec.get("raw") if isinstance(rec.get("raw"), dict) else {}
        source = rec.get("source") if isinstance(rec.get("source"), dict) else {}
        explained = None
        if "ses" in raw or rec.get("execute_code") is not None:
            explained = _explain_ses(rec, table)
        display = _display_buff_groups(rec.get("display_buffs"), "来源")
        for target in rec.get("targets") or []:
            if isinstance(target, dict):
                display.extend(_display_buff_groups(target.get("display_buffs"), "目标"))
        identities = by_record.get(rec.get("index"), [])
        fighter_id = source.get("fighter_id") if source else None
        team_id = source.get("team_id") if source else None
        unit = _uid(team_id, fighter_id) if (fighter_id is not None and team_id is not None) else None
        changesets, unbatched, cs_notes = _collect_record_changesets(rec)
        if rec.get("kind") == "representer_event":
            locate_hint = "psychic_deferred" if rec.get("index") in psychics else "sync_only"
        else:
            locate_hint = None
        attack = _record_attack(rec)
        # A5：`fbs` 只有「常规队列开启」为真时才由服务端写出，缺省 = 额外出手
        # （官方 `I:battle/data/RoundResult.as:44,120-123`：默认 false，`hasOwnProperty("fbs")` 才覆盖）。
        # 旧检查结果没有 fbs_present 字段时按原始记录现算，判定仍只用 `regular`（= fbs is True）。
        fbs_present, fbs_raw = _fbs_fields(rec, raw)
        orrt_raw = raw.get("orrt") if rec.get("kind") == "unclassified" else None
        entry = {"record": rec.get("index"), "path": rec.get("path"), "kind": rec.get("kind"),
                 "unit": unit, "team": team_id,
                 "execute_buffer_id": rec.get("execute_buffer_id") or raw.get("epbi"),
                 "skill_id": rec.get("skill_id"), "execute_code": rec.get("execute_code"),
                 # 完整回合划分（只读展示字段）：大回合号 csn、该方累计完整回合号 pr、是否常规队列开启 fbs
                 "round": rec.get("reported_round_number"),
                 "player_round": rec.get("reported_player_round_number"),
                 "regular": rec.get("from_normal_queue"),
                 # fbs 官方标记显式化：缺省即额外出手（只作可核对字段，不改 regular 判定）
                 "fbs_present": fbs_present, "fbs_raw": fbs_raw,
                 # 未识别 orrt：官方语义是「非 1 即代表记录」，本实现只认 2（只写诊断，不改 kind）
                 "orrt_raw": orrt_raw,
                 # ses 解释：原码仍在 execute_code 与 raw 里；缺表/未登记/非法都照实写，不猜含义
                 "skill_execute": explained, "display_buffs": display,
                 "changesets": changesets, "unbatched": unbatched, "changeset_notes": cs_notes,
                 "identity_changes": identities, "dimensions": _dimensions(rec),
                 "dimensions_summary": _dimensions_summary(rec),
                 "attack": attack, "locate_hint": locate_hint,
                 "prediction_supported": False}
        entry["has_diagnostics"] = bool(rec.get("execute_code") is not None or display or identities
                                        or changesets or unbatched or entry["execute_buffer_id"]
                                        or attack)
        counts["records"] += 1
        if entry["has_diagnostics"]:
            counts["records_with_diagnostics"] += 1
        if explained is not None:
            counts["ses_present"] += 1
            if explained.get("known"):
                counts["ses_known"] += 1
            elif explained.get("legal") is False:
                counts["ses_illegal"] += 1
            elif explained.get("legal") is True:
                counts["ses_unknown"] += 1
            if "缺少 SkillExecuteXML 小表" in (explained.get("source") or ""):
                counts["ses_missing_table"] += 1
        counts["display_buff_items"] += sum(len(group["items"]) for group in display)
        counts["identity_changes"] += len(identities)
        counts["identity_unknown_units"] += len([e for e in identities if not e.get("unit")])
        if rec.get("kind") == "unclassified":
            counts["records_unclassified"] += 1
        records.append(entry)

    # 跨记录比较 t=4 资源条上限截断标记 capped
    all_t4_events = []
    for entry in records:
        for cs in entry.get("changesets") or []:
            for ev in cs.get("events") or []:
                if ev.get("t") == 4:
                    all_t4_events.append(ev)
        for ev in entry.get("unbatched") or []:
            if ev.get("t") == 4:
                all_t4_events.append(ev)

    t4_by_team = {}
    for ev in all_t4_events:
        t_id = ev.get("team_id")
        if t_id is not None:
            t4_by_team.setdefault(t_id, []).append(ev)

    for t_id, ev_list in t4_by_team.items():
        for idx in range(len(ev_list) - 1):
            cur_ev = ev_list[idx]
            next_ev = ev_list[idx + 1]
            cur_max = cur_ev.get("max")
            cur_new = cur_ev.get("new")
            next_old = next_ev.get("old")
            if (isinstance(cur_max, (int, float)) and not isinstance(cur_max, bool)
                    and isinstance(cur_new, (int, float)) and not isinstance(cur_new, bool)
                    and isinstance(next_old, (int, float)) and not isinstance(next_old, bool)
                    and cur_new == cur_max and next_old > cur_max):
                cur_ev["capped"] = True

    source_note = ("调用方传入的 SkillExecuteXML 快照（%d 条返回码）" % len(table)
                   if isinstance(table, dict) else battle.get("skill_execute_source"))
    if not isinstance(source_note, str):
        source_note = ("调用方传入的 SkillExecuteXML 快照（%d 条返回码）" % len(table)
                       if isinstance(table, dict) else "缺少 SkillExecuteXML 小表：只保留原码，不猜含义")
    return {"records": records, "counts": counts,
            "empty": counts["records_with_diagnostics"] == 0,
            "prediction_supported": False,
            "observation_label": "战报观察，不计入预测一致率",
            "skill_execute_source": source_note,
            # A4：协议字段口径块（死字段 / 同名不同义 / 缺段 / 缺省方向），零行为改动
            "protocol_fields": _protocol_fields(counts["ashp_present"], counts["ashp_nonzero"],
                                               counts["records_unclassified"]),
            "note": "结构化协议诊断：ses 解释、状态显示串、身份变化 before/after；与引擎预测分开，"
                    "不写入 log、不进棋盘，也不计入任何一致率",
            "dimensions_note": "isse（真正受击）、ishit（命中）、isIm（免疫）、ses（执行返回码）"
                               "是不同维度，不合成「攻击成功/必定失败」"}


def _handled(eng, uid):
    """单位挂了专属处理器或子句翻译插件：额外出手与灵盾检查只统计这些单位（词条插件不产生这两类效果）。"""
    u = eng.units.get(uid)
    return bool(u and (u.spec["handlers"] or any(isinstance(p, dict) and "plugin" in p for p in u.spec["plugins"])))


def _shield_gains(rec):
    """本条记录中各单位获得的灵盾：cn/tn 的 ab_shps、bb_shps 正数项，{uid: [数值]}。"""
    out = {}
    items = [(rec.get("source"), (rec.get("raw") or {}).get("cn") or {})]
    items += [(t, (t.get("raw") or {}).get("tn") or {}) for t in rec.get("targets") or []
              if t.get("kind", "fighter") == "fighter"]
    for who, numbers in items:
        if not who:
            continue
        for key in ("ab_shps", "bb_shps"):
            for part in str(numbers.get(key) or "").split(","):
                fields = part.split("_")
                value = _num(fields[1]) if len(fields) >= 2 else None
                if value is not None and value > 0:
                    out.setdefault(_uid(who["team_id"], who["fighter_id"]), []).append(value)
    return out


def _close_shield_window(eng, window, check):
    """对照一条记录的灵盾获得：战报记在该条（含其后完整回合结束的获得），引擎取从执行到下一条记录开始前的事件。"""
    if window is None:
        return
    ctx, actual, start = window
    predicted, no_base = {}, set()
    for e in eng.log[start:]:
        if e["type"] == "灵盾":
            predicted.setdefault(e["unit"], []).append(float(e["value"]))
        elif e["type"] == "不支持" and "没有基础生命值上限" in e["message"]:
            no_base.add(e["message"].split(" ", 1)[0])
    for uid in sorted(set(actual) | set(predicted)):
        if not _handled(eng, uid):
            check.skip("未建模")
            continue
        if uid in no_base:                   # 按基础生命比例的灵盾算不出：不计入一致率
            check.skip("缺少基础生命")
            continue
        exp, got = sorted(actual.get(uid, [])), sorted(predicted.get(uid, []))
        check.check(exp == got, dict(ctx, unit=uid), exp, got)


def _close_psychic_soul_window(eng, window, check, actions, buffers, stop,
                               diagnostics=None, applied=None):
    """逐技能记录对账引擎在记录窗口内发出的通灵之魂资源变化。

    窗口关闭时顺带补「目标侧扣魂」（t19，见 `_psychic_target_deductions`）：战报里
    「攻击命中 → 扣玩家层通灵之魂」的条目此前完全不进引擎，导致 `psychic_soul` 的
    「预测 − 战报」正好差一个扣魂量（t18 例 5）。

    **只补引擎自己没解释掉的部分**：同一条记录里引擎的插件早就建模了部分扣魂
    （`插件 精灵:7355:秩序`、`插件 奇迹:星`、`插件 精灵:7403:奈非利塔`、`插件 子句:7355:ultimate:2` 等，
    实测 `new-10-07-qiji2` 32 条扣魂记录全部已被引擎扣过）——再扣一次就是重复计数。
    所以先看窗口内**引擎自己**的负向通灵之魂变化，能抵掉的额度先从报告扣魂里扣掉，
    剩下的才当「未建模的扣魂」补上；扣不动（魂不够）时按实扣并记诊断。
    """
    if window is None:
        return
    rec, position, start, ctx = window
    deductions = {}
    for team, amount, raw in _psychic_target_deductions(rec, {t: v["pbid"] for t, v in buffers.items()}):
        deductions.setdefault(team, []).append((amount, raw))
    for team, values in buffers.items():
        predicted = 0
        explained = 0                                # 引擎自己已经扣掉的量（抵报告扣魂用）
        for event in eng.log[start:stop]:
            if (event.get("type") != "阵营资源" or event.get("resource") != "通灵之魂"
                    or event.get("team") != team or event.get("source") == "通灵消耗"):
                continue
            before, after = _num(event.get("before")), _num(event.get("after"))
            if before is None or after is None:
                continue
            predicted += after - before
            if after < before and event.get("source") != "战报扣魂":
                explained += before - after
        for amount, raw in deductions.get(team, []):
            take_from_report = min(amount, explained)
            explained -= take_from_report
            remaining = amount - take_from_report
            if remaining <= 0:
                # 引擎自己已经扣过（等额或更多），不重复扣；但仍留一条明细，
                # 否则「战报要扣、引擎已扣」的条目在产物里完全看不见（t21 A3）
                if applied is not None:
                    applied.append({"record": rec.get("index"), "team": team, "amount": amount,
                                    "explained_by_engine": take_from_report, "applied": 0,
                                    "before": None, "raw": raw, "suppressed": True})
                continue
            current = _num(((eng.resources.get(team) or {}).get("通灵之魂") or {}).get("value")) or 0
            if current <= 0:
                if diagnostics is not None:
                    # 数字用 %g（不要打出 2.0），并点明常见原因：引擎的增益/消耗模型没建模全（t21 A4）
                    diagnostics.append("%s：战报要扣阵营 %s 通灵之魂 %g，但引擎当前为 0，这次没有扣"
                                       "（可能是该队的增益/消耗还没建模全，也可能扣魂发生在别处；原始条目 %r）"
                                       % ("第 %s 条记录" % rec.get("index"), team, remaining, raw))
                continue
            applied_now = min(remaining, current)
            if applied_now < remaining and diagnostics is not None:
                diagnostics.append("%s：战报要扣阵营 %s 通灵之魂 %g，引擎只有 %g，按 %g 扣"
                                   "（差额可能是该队的增益还没建模全；原始条目 %r）"
                                   % ("第 %s 条记录" % rec.get("index"), team, remaining, current,
                                      applied_now, raw))
            before_value = current
            eng.change_resource(team, "通灵之魂", -applied_now, "战报扣魂")
            predicted -= applied_now
            if applied is not None:
                applied.append({"record": rec.get("index"), "team": team, "amount": amount,
                                "explained_by_engine": take_from_report,
                                "applied": applied_now, "before": before_value, "raw": raw,
                                "suppressed": False})
        # 本条记录里这一队有战报扣魂时，即使引擎净变化是 0（例如 +2 与 −2 互相抵消、
        # 或被闸门整条抵掉）也要对账：predicted=0 与 actual=0 同样是一条有效结论，
        # 不能因为「预测恰好为 0」就把分母丢掉（t21 A1：f21-e13 的 6 条）。
        if predicted == 0 and not deductions.get(team):
            continue
        actual = _psychic_soul_actual(actions, position, values["pbid"], values.get("mp"))
        if actual is None:
            check.skip("战报通灵之魂变化不可知")
            continue
        check.check(actual == predicted, dict(ctx, team=team), actual, predicted)


def _sp_first(team_speeds):
    total = {}
    for s in team_speeds or []:
        if s.get("sp") is not None:
            total[s["team_id"]] = total.get(s["team_id"], 0) + s["sp"]
    if len(total) != 2 or len(set(total.values())) != 2:
        return None
    return max(total, key=total.get)


SP_OBSERVATION_NOTE = ("玩家层速度 sp（官方 `I:battle/data/PlayerInfo.as:31-33,59-68` 的 playerSpeed）"
                       "与战报首手方高度相关，但 battle SWF 里没有任何 sp 使用点："
                       "「sp 高的一方先手」属推断（U13），只作观察，不参与先手判定（一致率不变）")


def _sp_observation(team_speeds):
    """玩家层速度 sp 的观察结果（不是判定）：按队求和给出顶队、平手与缺值。

    与 `_sp_first` 的差别：这里**不管**有没有结论都把明细留下来（平手、缺面板都照实写），
    供诊断与页面显示；判定仍由引擎队列给出（`first_side`），一行都不改。

    累加口径与 `_sp_first` 一致：**任意队伍号**都累加（不写死 0/1），缺值的队伍照实进 `missing`。
    非常规队伍号（例如 2/3）按原值出现在 `totals`/`missing` 里；`top` 仍要求恰好两个队且数值不同，
    与 `_sp_first` 的「必须两队且不并列才给结论」相同。
    """
    items, totals, missing = [], {}, []
    for s in team_speeds or []:
        if not isinstance(s, dict):
            continue
        team, sp = s.get("team_id"), s.get("sp")
        if team is None:
            continue
        ok = isinstance(sp, (int, float)) and not isinstance(sp, bool)
        items.append({"team_id": team, "sp": sp if ok else None})
        if ok:
            totals[team] = totals.get(team, 0) + sp
        elif team not in missing:
            missing.append(team)
    top, tie = None, False
    if len(totals) == 2:
        values = sorted(totals.values())
        if values[0] == values[1]:
            tie = True
        else:
            top = max(totals, key=totals.get)
    return {"sp": items, "totals": {str(k): v for k, v in totals.items()},
            "top": top, "tie": tie, "missing": sorted(missing, key=str), "note": SP_OBSERVATION_NOTE}



def _psychic_buffer_ids(battle):
    """{阵营 id: 玩家层通灵 buffer id}；战报原始 or.team[].players[].ppbf.pbid 里的值（研究第 1 节）。"""
    return {team_id: values["pbid"] for team_id, values in _psychic_buffer_values(battle).items()}


def _psychic_buffer_values(battle):
    """{阵营 id: {pbid, mp, cp}}；读取玩家层通灵资源初值与显示上限。"""
    out = {}
    raw = (battle.get("raw") or {}).get("or") or {}
    for team in raw.get("team") or []:
        if not isinstance(team, dict):
            continue
        for player in team.get("players") or []:
            if not isinstance(player, dict):
                continue
            buffer = player.get("ppbf") or {}
            pbid = buffer.get("pbid")
            if isinstance(pbid, int) and not isinstance(pbid, bool):
                out.setdefault(team.get("id"), {"pbid": pbid, "mp": buffer.get("mp"),
                                                  "cp": buffer.get("cp")})
    return out


def _psychic_soul_entries(rec, pbid):
    """记录中属于该阵营的 t=4 通灵之魂变化。"""
    return [(change.get("raw") or {}) for change in rec.get("changes") or []
            if (change.get("raw") or {}).get("t") == 4
            and (change.get("raw") or {}).get("pbid") == pbid]


def _is_psychic_trigger_entry(raw):
    """一条 t=4 条目是不是「通灵触发」：`isse` 真且 `proa == 0`（整条魂被消耗）。

    这是**唯一**一份判据：记录级的 `_has_psychic_consumption`（决定要不要开窗）与事件级的
    `_psychic_consumed`（消耗量，喂 `psychic_events()`）都调用它。两处原先各写一遍，
    改一处忘另一处会让「窗口边界」与「通灵触发识别」静默不一致。
    `proa` 经 `_num` 按数值比较（`0`/`0.0`/`False` 都算 0，缺失或非数字不算触发）：
    95×2 场语料里 `isse` 只有 True/False、`proa` 只有 int（`tmp/round6/impl/scan_t4.json`），
    所以与旧实现逐字等价。
    """
    return raw.get("isse") is True and _num(raw.get("proa")) == 0


def _has_psychic_consumption(rec, buffers):
    """记录里是否带「通灵触发」式的 t=4 条目：`isse` 真且 `proa == 0`（整条魂被消耗）。

    这类代表事件（就是 `psychic_events()` 认得的那些）**不开**通灵之魂窗口：窗口的 `actual`
    从本条首条目的 `prob`（**变更前**值）起算，必然把整笔通灵消耗算进去，而 `predicted` 按设计
    排除 `通灵消耗` 来源（见 `_close_psychic_soul_window`），两侧不可能对上（t29 实测
    0/298 命中）。「非触发」的代表事件（目前只见到 `epbi=200209` 的大回合开始）才开窗，
    那正是满条隐藏增量唯一还能补进 diff 的位置（f21-e13 #37→#43、f21-e14-e15 #42→#49）。
    """
    for values in buffers.values():
        for entry in _psychic_soul_entries(rec, values["pbid"]):
            if _is_psychic_trigger_entry(entry):
                return True
    return False


def _psychic_deduction_amount(raw):
    """一条 t=4 的扣魂量：优先 `vc`（= proa − prob），缺失时用 `prob − proa`；不是负数返回 0。

    官方语义（`I:battle/data/PlayerInfo.as` 的 pbid 资源条 + t18 实测）：`prob` 是扣前值、
    `proa` 是扣后值、`vc` 是带符号变化，负值 = 魂被扣掉。
    """
    vc = _num(raw.get("vc"))
    if vc is None:
        prob, proa = _num(raw.get("prob")), _num(raw.get("proa"))
        if prob is not None and proa is not None:
            vc = proa - prob
    if vc is None or vc >= 0:
        return 0
    return -vc


def _has_psychic_deduction(rec, buffers):
    """记录里是否有「非通灵触发、但扣了魂」的 t=4 条目（`_psychic_deduction_amount` 为正）。

    这类条目在**技能记录**上由 `_psychic_target_deductions` 在窗口关闭时补扣进引擎，所以窗口能对上；
    但那个函数**只处理技能记录**（代表事件上 `vc<0` 的 413 条全是通灵触发本身，再补一次会重复计数）。
    代表事件开窗时没有这道补扣，窗口值（`after − before`）会含扣魂而 `predicted` 不含 ⇒ 必然记成
    一条假失败（N1：`expected −N / predicted 0` 这类差异）。当前 95×2 场语料里这类条目 **0 条**，
    所以加守卫不改语料行为，只挡住未来新语料里「代表事件带非触发扣魂」的记录。
    """
    for values in buffers.values():
        for entry in _psychic_soul_entries(rec, values["pbid"]):
            if _is_psychic_trigger_entry(entry):
                continue
            if _psychic_deduction_amount(entry):
                return True
    return False


def _psychic_target_deductions(rec, buffers):
    """战报里的「目标侧扣魂」：t=4、玩家层目标（`role=目标`/`role_field=tn`/无 fighter_id）、
    `pbid` 就是该队通灵条、且变化为负 → [(阵营, 扣除量, 原始条目)]。

    这类条目**不是通灵触发**——官方通灵是「扣光全部（`proa==0`）且 `isse` 真」，而它们
    `isse=false`；`psychic_events()` 的两道过滤（只认代表事件、要求 `epbi` 命中）也从不把它们当触发器。
    但引擎此前完全不扣魂，于是 `psychic_soul` 的「预测 − 战报」会正好差一个扣魂量
    （t18 例 5：`new-10-05-nmn-vs-sbn` 第 17/25/60/69 条，差额 2 = 被忽略的 `vc:-2`）。
    所以只补「扣魂」这一侧，**不动 `_psychic_consumed` 的判据**（该判据与 `_has_psychic_consumption`
    共用 `_is_psychic_trigger_entry`，t4 工程债归一，语义不变）。
    """
    if not isinstance(rec, dict) or rec.get("kind") != "skill":
        return []
    # 只有技能记录才有 psychic_soul 的对账窗口（`psychic_soul_window` 在同一条记录上开）。
    # 代表事件上也有 `vc<0`（95 场实测 413 条，**全部是玩家层目标**），但那 413 条就是
    # 通灵触发本身——魂已被 `trigger_psychic` 消耗全部，再按「扣魂」补一次会重复计数。
    out = []
    for change in rec.get("changes") or []:
        raw = change.get("raw")
        if not isinstance(raw, dict) or raw.get("t") != 4:
            continue
        subject = change.get("subject") or {}
        if subject.get("role") != "目标" or subject.get("role_field") != "tn":
            continue
        if subject.get("fighter_id") is not None:      # 只认玩家层目标（精灵目标上的 t=4 不存在）
            continue
        team = subject.get("team_id")
        if team not in buffers or raw.get("pbid") != buffers[team]:
            continue
        amount = _psychic_deduction_amount(raw)
        if amount:
            out.append((team, amount, raw))
    return out



def _psychic_soul_actual(actions, position, pbid, mp):
    """按战报 t=4 变化计算该技能记录的通灵之魂变化；不可知时返回 None。"""
    entries = _psychic_soul_entries(actions[position], pbid)
    if not entries:
        return 0
    before = _num(entries[0].get("prob"))
    if before is None:
        return None
    after = None
    for later in actions[position + 1:]:
        following = _psychic_soul_entries(later, pbid)
        if following:
            after = _num(following[0].get("prob"))
            break
    if after is None:
        after = _num(entries[-1].get("proa"))
        if after is None or (mp is not None and after == _num(mp)):
            return None
    return after - before


def _psychic_consumed(rec):
    """代表事件里的通灵消耗量：变化中 `isse` 真、`proa=0` 的 t=4 条目（消耗量 = prob）。

    是否「通灵触发」由 `_is_psychic_trigger_entry` 与 `_has_psychic_consumption` 共用，
    这里不再自己写一遍判据；`prob` 必须是数值才认（否则拿不到消耗量，按「不是触发」处理）。
    """
    for change in rec.get("changes") or []:
        raw = change.get("raw") or {}
        if (raw.get("t") == 4 and _is_psychic_trigger_entry(raw)
                and isinstance(raw.get("prob"), (int, float)) and not isinstance(raw.get("prob"), bool)):
            return raw["prob"]
    return None


def psychic_events(battle):
    """战报 → {代表事件 index: {"team", "unit" (uid), "consumed", "nth"}}。

    判据（14 场 127/127）：代表事件的 epbi 等于该方玩家层的通灵 buffer id，且带一条消耗变化；
    通灵师是该事件之后下一条同队技能记录的出手者，找不到时 unit 为 None 并记 diagnostics。
    unit 为 uid 字符串（阵营不在输入中时是「阵营:单位」占位），nth 是该队第几次通灵（从 1 起）。
    """
    buffers = _psychic_buffer_ids(battle)
    actions = battle.get("actions") or []
    out, counted = {}, {}
    for position, rec in enumerate(actions):
        if rec.get("kind") != "representer_event":
            continue
        team_id = (rec.get("source") or {}).get("team_id")
        if team_id not in buffers or rec.get("execute_buffer_id") != buffers[team_id]:
            continue
        consumed = _psychic_consumed(rec)
        if consumed is None:
            continue
        counted[team_id] = counted.get(team_id, 0) + 1
        unit = None
        for later in actions[position + 1:]:
            src = later.get("source") or {}
            if later.get("kind") == "skill" and src.get("team_id") == team_id:
                unit = _uid(team_id, src.get("fighter_id"))
                break
        event = {"team": team_id, "unit": unit, "consumed": consumed, "nth": counted[team_id]}
        if unit is None:
            event["diagnostics"] = ["第 %s 条记录（阵营 %s）是通灵触发，但之后没有同队的技能记录，通灵师未知"
                                    % (rec.get("index"), team_id)]
        out[rec.get("index")] = event
    return out


def _fire_psychic(eng, event, psychic_log, diagnostics, where):
    """在通灵触发的那条记录处触发引擎时机「通灵」：行动者是通灵师，没有目标，event_team 是通灵方。"""
    uid, team = event["unit"], event["team"]
    if uid is None:
        diagnostics.extend(event.get("diagnostics") or [])
        return
    if uid not in eng.units:
        diagnostics.append("%s：通灵师 %s 不在输入中，这次通灵不触发效果" % (where, uid))
        return
    fired = eng.trigger_psychic(team, uid, "战报通灵", consumed=event["consumed"])
    psychic_log.append({"type": "通灵", "unit": uid, "team": team, "consumed": event["consumed"],
                        "nth": event["nth"], "engine_value": fired["engine_value"]})


# ---------------------------------------------------------------- other 技能倍率兜底（Wave 16 P0-2）
#
# 重放里 kind == "other" 的技能（契约变身/形态技能、战报技能号与引擎技能槽对不上）以前一律造
# {"id": sid, "multiplier": None}，引擎于是在 engine.py:2118 报「技能 X 的伤害倍率未知」并整段不出伤害：
# 32 场 PVP 重放共 51 次，全部落在变身/形态技能上；独立模拟 0 次（引擎自己只选普攻/超杀）。
# Wave 16 按三级优先级补齐骨架，**kind 保持 other**（checks["skill_choice"] 仍按「其他技能」跳过）：
#   1 同局单位技能表（零 I/O）：契约精灵/克隆模板/天觉模板/通灵形态就持有该技能；
#   2 调用方传入的 src（inputs.skill_entry，官方原文）；
#   3 仓库 cache/ 的离线资源（只读、不联网），覆盖同局没有对应皮肤单位的 107629/207629 等。
# 三级都拿不到倍率时仍返回 {"id": sid, "multiplier": None}（原行为），不把无倍率的辅助技当攻击技。

_OFFLINE_SKILL_SRC = {"loaded": False, "src": None}
# load_sources 会无条件读的离线资源键：interfaces（参数名）、图鉴两张、PetDataService、
# battleconfig（技能/克制）、sacredequipmentservice（星轮/神觉）、formationservice（转换技）、
# idealpetservice、configureformation，以及 load_config 需要的 petbadgeservice /
# astrolabeservice / stargodservice。multipleformpet / arenav3service / qualifyingcompetitionservice
# 都有「缺表」分支，不必读（少读一份是一份）。
_OFFLINE_MIN_KEYS = ("interfaces", "petdictionarydata", "petdictionarydataupdate", "petdataservice",
                     "battleconfig", "sacredequipmentservice", "formationservice",
                     "idealpetservice", "configureformation", "petbadgeservice",
                     "astrolabeservice", "stargodservice")


def _repo_cache_dir():
    """仓库自带的离线缓存目录（本文件在 <仓库>/aoqi_sim/ 下）。"""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cache")


def offline_skill_src():
    """离线缓存里的官方来源（懒加载并缓存，**绝不联网**）。

    目录不存在、离线资源缺版本或解析失败时一律静默缓存 None 并返回 None——兜底失败就退回原行为，
    不把异常抛给重放调用方。测试可以替换本函数以免真读缓存（见 tests/sim/test_wave16_fixes.py）。
    """
    if _OFFLINE_SKILL_SRC["loaded"]:
        return _OFFLINE_SKILL_SRC["src"]
    _OFFLINE_SKILL_SRC["loaded"] = True
    src = None
    try:
        cache = _repo_cache_dir()
        if os.path.isdir(cache):
            from aoqi_client.resources import offline_fetch

            from .sources import load_sources

            fetched = offline_fetch(cache, keys=_OFFLINE_MIN_KEYS, log=lambda *_a, **_k: None)
            src = load_sources(fetched.files)
    except Exception:                                # noqa: BLE001 - 兜底路径，失败即回退
        src = None
    _OFFLINE_SKILL_SRC["src"] = src
    return src


def _skill_has_damage(entry):
    """技能条目是否带可结算的伤害骨架（倍率或合计倍率）。"""
    return isinstance(entry, dict) and (entry.get("multiplier") is not None
                                        or entry.get("split_total") is not None)


def _spec_skill_entries(spec):
    """单位定义里可能出现的技能条目（只读遍历，不改入参）。"""
    if not isinstance(spec, dict):
        return
    holders = [spec.get("skills"), spec.get("form_skills")]
    psychic = spec.get("psychic")
    if isinstance(psychic, dict):
        # 通灵形态的普攻/超杀：inputs 写在 psychic["form"]（老结构试过 psychic["form_skills"]）
        holders.append(psychic.get("form_skills"))
        holders.append(psychic.get("form"))
    summon = spec.get("summon")
    if isinstance(summon, dict):
        holders.append(summon.get("skills"))
    holders.append(spec.get("skill_book"))
    for holder in holders:
        if not isinstance(holder, dict):
            continue
        for entry in holder.values():
            if isinstance(entry, dict):
                yield entry


def _same_skill_id(left, right):
    """技能号比较（战报给 int，skill_book 的键与部分条目是字符串）。"""
    try:
        return int(left) == int(right)
    except (TypeError, ValueError):
        return False


def _resolve_other_skill(sid, eng, src=None):
    """kind == "other" 的技能 → 带倍率骨架的技能条目（浅拷贝，不动原单位 spec）。

    三级优先级见文件上方注释；返回条目的 `multiplier_source` 写明倍率来源，便于审计。
    """
    for uid in sorted(eng.units, key=str):
        spec = getattr(eng.units[uid], "spec", None)
        for entry in _spec_skill_entries(spec):
            if _same_skill_id(entry.get("id"), sid) and _skill_has_damage(entry):
                skill = dict(entry)
                skill["multiplier_source"] = "同局单位技能表"
                return skill
    from .inputs import skill_entry

    if src:
        try:
            entry = skill_entry(src, sid)
        except Exception:                            # noqa: BLE001 - 缺表/解析失败一律当拿不到
            entry = None
        if _skill_has_damage(entry):
            skill = dict(entry)
            skill["multiplier_source"] = "官方原文(src)"
            return skill
    cached = offline_skill_src()
    if cached:
        try:
            entry = skill_entry(cached, sid)
        except Exception:                            # noqa: BLE001
            entry = None
        if _skill_has_damage(entry):
            skill = dict(entry)
            skill["multiplier_source"] = "官方原文(离线缓存)"
            return skill
    return {"id": sid, "multiplier": None}


_SIBLING_SKILLS = {"src_id": None, "index": None}
# 「同本体皮肤技能槽」索引（Wave 17 P0-1）：32 场 PVP 里 3 个 uid、6 场的装配 race 与战报开战 race
# 是不同皮肤（7721 vs 7629），`skill_for` 永远返回装配皮肤的技能号，战报的 107629/207629 被判成
# other —— 连带 `skill["kind"] == "ultimate"` 的 [变身契约] 触发器一次都不成立（Wave 17 Phase 1
# §4.2 的 A1/C1 合计 20 次）。本组函数只把这种「同本体其它皮肤的技能号」按该皮肤的技能槽归类，
# **不改技能骨架**（骨架仍由 `_resolve_other_skill` 按 sid 取），也**不写**任何单位 spec。


def _sibling_base(race, parents):
    """沿 groupRaceId 链归并到本体 raceId（防环：链上重复、自指或断链立即停）。"""
    seen = set()
    current = race
    while True:
        seen.add(current)
        parent = parents.get(current, 0)
        if not parent or parent == current or parent in seen:
            return current
        current = parent


def _sibling_skill_index(dictionary):
    """图鉴表 → 同本体技能槽索引（只读，按 `id(dictionary)` 在进程内缓存一次）。

    返回 `{"base_of": {race: 本体 race}, "owners": {技能号: [(race, "normal"|"ultimate"), ...]}}`；
    表为空或不可用时返回 None，调用方退回「不归类」的原行为。
    """
    if not isinstance(dictionary, dict) or not dictionary:
        return None
    if _SIBLING_SKILLS["src_id"] == id(dictionary) and _SIBLING_SKILLS["index"] is not None:
        return _SIBLING_SKILLS["index"]
    parents, owners = {}, {}
    for key, record in dictionary.items():
        if not isinstance(record, dict):
            continue
        try:
            race = int(record.get("raceId") or key)
        except (TypeError, ValueError):
            continue
        try:
            parent = int(record.get("groupRaceId") or 0)
        except (TypeError, ValueError):
            parent = 0
        parents[race] = 0 if parent == race else parent
        for field, slot in (("norSkillNo", "normal"), ("ultSkillNo", "ultimate")):
            try:
                sid = int(record.get(field) or 0)
            except (TypeError, ValueError):
                continue
            if sid:
                owners.setdefault(sid, []).append((race, slot))
    index = {"base_of": {race: _sibling_base(race, parents) for race in parents},
             "owners": owners}
    _SIBLING_SKILLS["src_id"] = id(dictionary)
    _SIBLING_SKILLS["index"] = index
    return index


def _sibling_skill_kind(unit, sid, src=None):
    """技能号属于「同一本体的其它皮肤/形态种族」的哪个技能槽，命中返回 normal/ultimate，否则 None。

    `src` 显式传入时按 `src["dictionary"]` 建索引；`src is None` 时复用 `offline_skill_src()`
    （只读仓库 cache/、绝不联网；拿不到就返回 None）。本体的取法：优先装配期算好的
    `spec["base_race_id"]`，缺失时按图鉴 groupRaceId 链归并 `spec["race_id"]`。
    """
    if sid is None:
        return None
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return None
    if src is not None:
        index = _sibling_skill_index((src or {}).get("dictionary"))
    else:
        cached = offline_skill_src()
        index = _sibling_skill_index((cached or {}).get("dictionary")) if cached else None
    if not index:
        return None
    owners = index["owners"].get(sid)
    if not owners:
        return None
    spec = getattr(unit, "spec", None) or {}
    mine = spec.get("base_race_id")
    if mine is None:
        mine = index["base_of"].get(spec.get("race_id"), spec.get("race_id"))
    try:
        mine = int(mine)
    except (TypeError, ValueError):
        return None
    for owner_race, slot in owners:
        if index["base_of"].get(owner_race, owner_race) == mine:
            return slot
    return None


def _sibling_skill_allowed(engine, uid):
    """同本体皮肤技能号归类的前置条件：单位不在变身期（[变身契约] / [变身]）。

    变身期间技能已按来源单位走（`skill_for` 的契约分支 / `begin_morph`），此时把本体皮肤的
    技能槽套回来会归错；[龙形态]/[圣盾形态]/[圣剑形态] 不走这里（技能号由引擎自己换）。
    """
    return (not engine.statuses.has(uid, TRANSFORM_STATUS)
            and not engine.statuses.has(uid, MORPH_STATUS))


def replay(battle_input, battle, plugins, handlers=None, skill_execute=None, src=None):
    """逐步重放一场战报。

    `skill_execute` 是可选的 SkillExecuteXML 快照（{返回码: {name, effect_id, type}}），用来解释
    每条出手记录的 ses：不传时依次用战报检查结果里的小表快照（`battle["skill_execute_table"]`，
    旧版检查结果没有该键）与已算好的解释；都没有就只保留原码并写明缺表。旧调用不受影响。

    `src` 是可选的官方来源（`sources.load_sources` 的结果）：只有 kind == "other" 的技能要补倍率骨架
    时才用到（第二级优先级）；不传时先查同局单位技能表，再查仓库 `cache/` 离线缓存（只读、不联网）。
    """
    inp = copy.deepcopy(battle_input)
    inp.setdefault("scene", {})["stop_on_unsupported"] = False
    eng = Engine(inp, plugins, handlers=handlers)
    eng.psychic_external = True                  # 通灵按战报的代表事件触发，通灵管理器只收魂与执行效果
    eng.halt_on_end = False
    # SkillExecuteXML 小表：显式参数优先，其次用战报检查结果里的快照（旧版没有该键 → 只保留原码）
    execute_table = skill_execute if isinstance(skill_execute, dict) else None
    if execute_table is None and isinstance(battle.get("skill_execute_table"), dict):
        execute_table = battle["skill_execute_table"]
    unit_specs = {unit["uid"]: unit for unit in eng.input["units"]}
    checks = {key: _Check(key, name) for key, name in CHECKS}

    def observe_block(actor, target, cost, points, expected, power, no_block):
        """每段攻击扣点前比较资源判定与战报，不改变战斗结果。"""
        check = checks["block_power"]
        if eng.rules["block_mode"] != "power":
            check.skip("格挡模式不是 power")
        elif power:
            check.skip("终湮灵力")
        elif cost is None:
            check.skip("倍率未知")
        elif not target.panel or target.panel.get("格挡率") is None:
            # 格挡之力 = 格挡率 × 600（官方 LingChuSkillSulingConfig 属性说明：「进入战斗时，获得
            # #V1# 点[格挡之力]（[格挡之力]点数=格挡率*600）」）。目标没有面板（敌方未还原、天觉召唤
            # 未继承主人面板）时格挡率未知 ⇒ 格挡之力只能算成 0，预测必然偏低。这属于输入缺口，
            # 与 observe_dodge 的「攻击方缺少面板」同口径排除，不记成机制差异。
            check.skip("目标缺少格挡率面板")
        else:
            predicted = False if no_block else points >= cost   # 无视格挡或已换成免疫：预测不格挡
            check.check(predicted == expected, dict(ctx, unit=target.uid), expected, predicted,
                        block_power=points, cost=cost)

    def observe_dodge(actor, target, probability, expected):
        check = checks["dodge"]
        dodge_observed_targets.append((target.uid, expected))
        if expected is None:
            check.skip("未注入战报判定")
            return
        if ((not actor.panel or actor.panel.get("超物攻") is None)
                and actor.spec.get("race_id") not in WHITEBOARD_RACES):
            # 攻击方没有面板（非灵初精灵等）：命中率未知，概率按 0 命中算不可信，不计入一致率。
            # 试用白板精英特殊属性为 0（命中为 0 已由试用验证），没输入面板也照常检查
            check.skip("攻击方缺少面板")
            if expected:
                checks["block_power"].skip("闪避")
            return
        possible = probability > 0
        inconsistent = (expected and not possible) or (not expected and probability >= 1)
        check.check(not inconsistent, dict(ctx, unit=target.uid), expected,
                    "可能" if possible else "不可能", probability=probability)
        if expected:
            checks["block_power"].skip("闪避")

    immune_observed_segments = []

    def observe_immune(actor, target, event_hit, expected, skill_id, segment):
        check = checks["immune"]
        immune_observed_segments.append((target.uid, segment))
        if event_hit.get("dodged") and not event_hit.get("immune"):
            check.skip("闪避")
            return
        if expected is None:
            check.skip("缺少战报免疫标记")
            return
        predicted = bool(event_hit.get("immune"))
        check.check(predicted == expected,
                    dict(ctx, unit=target.uid, skill_id=skill_id, segment=segment),
                    expected, predicted)

    eng.block_observer = observe_block
    eng.dodge_observer = observe_dodge
    eng.immune_observer = observe_immune
    unexplained, diagnostics, damage_samples = [], [], []
    # B9：战报 cts 外单位（battle_report 登记 → inputs 透传到 sources.unknown_report_units）。
    # 它们只做聚合登记：不装配、不猜面板、不写逐条噪声诊断，也不进 unexplained 与一致率。
    report_only = _ReportOnlyUnits((battle_input or {}).get("sources", {}).get("unknown_report_units"))
    dodge_observed_targets = []
    # 观察同步的独立台账：使用说明见 _apply_identity_observation
    observation_ledger = {"events": [], "seen": set(), "counts": {}, "duplicate_skipped": 0,
                          "engine_morph_matched": [], "unpredicted": []}
    psychics = psychic_events(battle)
    actions = battle.get("actions") or []
    psychic_buffers = _psychic_buffer_values(battle)
    # 目标侧扣魂的归属判据只需要 pbid（t19）：单独算一份，避免每条记录都从 values 里取
    psychic_buffer_ids = {team: values["pbid"] for team, values in psychic_buffers.items()}
    psychic_log = []
    pending_psychic_reports = []
    pending_psychic_events = []
    psychic_deductions = []                      # 战报目标侧扣魂的实际应用明细（t19）

    def apply_reported_psychics(side):
        """在通灵管理器回合末预测之后、回合状态递减之前执行战报通灵。"""
        events = list(pending_psychic_events)
        pending_psychic_events[:] = []
        for event, where, rec in events:
            log_start = len(eng.log)
            _fire_psychic(eng, event, psychic_log, diagnostics, where)
            _sync_targets(eng, rec, diagnostics, where, report_only=report_only)
            for e in eng.log[log_start:]:
                e["report_record"] = rec.get("index")

    eng.psychic_report_callback = apply_reported_psychics

    def end_turn_with_psychic_check(side, record_index):
        """在重放实际处理回合末时，对账此前窗口的战报通灵与本次引擎预测。"""
        log_start = len(eng.log)
        eng.end_turn(side)
        window_events = eng.log[log_start:]
        predicted = set(event.get("team") for event in window_events
                        if event.get("type") == "通灵预测")
        # 强制通灵（[命运骤临]「立刻通灵」）与阈值型预测同属「引擎预测本次通灵」，只作诊断明细
        forced = set(event.get("team") for event in window_events
                     if event.get("type") == "通灵预测" and event.get("forced"))
        reports = list(pending_psychic_reports)
        pending_psychic_reports[:] = []
        reported = set(event["team"] for event in reports)
        for team in sorted(reported | predicted):
            report_records = [event["record"] for event in reports if event["team"] == team]
            check_record = report_records[0] if report_records else record_index
            checks["psychic_trigger"].check(
                (team in reported) == (team in predicted),
                {"record": check_record, "round": eng.round, "turn": None, "unit": "阵营 %d" % team,
                 "team": team, "forced": team in forced},
                team in reported, team in predicted)

    current_round, turns, prev_side, window = None, {}, None, None
    last_skill = [None, None, None]              # 上一条技能记录的 (阵营, 出手者, 大回合)
    preempt_round = set()                        # 本大回合开始时有[抢占先机]的单位（立即回合）
    # B10：大回合边界与「大回合首条技能记录」拆开。
    # 战报把「第 2、3 个大回合开始」的结算写成**代表事件**（11-25-13-22 的 rec 46/47 是 200209 的代表事件），
    # 旧写法要等该大回合第一条**技能**记录（rec 51）才 end_round/begin_round，龙化变身与复活因此晚了 5 条记录。
    # 现在：遇到新的大回合号就在**该大回合首条记录**（含代表事件）上收尾上一大回合并 begin_round；
    # 队列初始化 / 先手方 / begin_turn 仍留在该大回合首条**技能**记录（R1 的开场口径与旧行为逐位一致）。
    round_opened = False                         # 本大回合是否已经调用过 begin_round
    round_first = None                           # begin_round 返回的先手方（留给首条技能记录对账）
    round_skill_pending = False                  # 本大回合还没有技能记录完成 queue_init/first_side 对账
    # 先手方的观察字段（不是判定）：玩家层速度 sp。官方 battle SWF 里没有 sp 使用点，
    # 「sp 高者先手」是推断（U13），所以只记录、不参与 first_side 的 checked/matched。
    sp_observation = _sp_observation(battle.get("team_speeds"))
    first_side_rounds = []
    seeded_teams = set()
    for team_id, values in psychic_buffers.items():
        cp = _num(values.get("cp"))
        if cp is not None:
            eng.resources.setdefault(team_id, {})["通灵之魂"] = {"value": cp, "max": None}
            seeded_teams.add(team_id)
    # 战报玩家层的魂数（cp）已经是开战后的当前值：重放时不要再执行一次通灵技的「开战」收魂，
    # 否则起手多算一次（E 系列第 2 轮 R5：e10-a/e10-b 用 cp=5 播种后又 +5，提前一个完整回合触发通灵）。
    eng.psychic_souls_from_report = seeded_teams
    eng.links_allow_fresh_dead = True           # 战报会在记录末复活同记录阵亡的[待发连携]持有者（R6）
    eng.begin()
    psychic_soul_window = None
    # 查看器按战报记录号把日志与差异对齐：每处理完一条记录，把这段新增的日志标上它的记录号；
    # 开战到第一条记录之前的日志标 None。暂存后执行的通灵等效果记在执行时所在的那条记录上（近似）。
    tag_state = {"tagged": 0, "record": None}

    def tag_log(next_record):
        for event in eng.log[tag_state["tagged"]:]:
            event.setdefault("record", tag_state["record"])
        tag_state["tagged"] = len(eng.log)
        tag_state["record"] = next_record

    # 奇迹连打的段串：超杀按持有的奇迹拆段，战报里紧接的同施放者同技能记录依次对应各段（规格第二节「重放」）
    miracle_run = None
    last_closed = None                           # 刚结束的段串（施放者, 技能号）：紧接着的同类非常规记录是段数多出来的

    def observe_skipped_record(rec, where):
        # 不执行预测的记录仍有可追溯的协议观察；仅修改独立观察台账。
        for phase in (1, 2, None):
            _apply_identity_observation(eng, rec, observation_ledger, diagnostics, where, phase=phase,
                                        report_only=report_only)

    def open_round_at(rec):
        """B10 大回合边界：本条记录是不是某个新大回合的首条记录（含代表事件）。

        是 ⇒ 先收尾上一个完整回合（end_turn + 通灵对账）与大回合（end_round），再 begin_round(新号)，
        让「第 2、3 个大回合开始」的钩子（龙化变身、龙化复活/回血、[抢占先机]）落在战报同一条记录上。
        第 1 大回合**不在这里** begin_round：那一步仍由该大回合首条技能记录执行，R1 队列初始化与旧行为一致；
        同一大回合内的后续记录只返回 False（不重复开回合）。

        放在代表事件处理**之后**调用：本条记录的通灵之魂/灵盾窗口口径与旧行为一致（先关窗口再开新回合），
        只有引擎事件的时间戳前移到这条记录上。
        """
        nonlocal current_round, prev_side, round_opened, round_first, round_skill_pending, preempt_round
        rnd = rec.get("reported_round_number")
        if not isinstance(rnd, int) or isinstance(rnd, bool) or rnd == current_round:
            return False
        if current_round is None:               # 第 1 大回合：只记账，begin_round(1) 留给首条技能记录
            current_round = rnd
            round_skill_pending = True
            return True
        if prev_side is not None:               # 上一个完整回合的收尾只做一次（首条技能记录不再重复）
            end_turn_with_psychic_check(prev_side, rec.get("index"))
            prev_side = None
        eng.end_round()
        current_round = rnd
        round_first = eng.begin_round(rnd)
        round_opened = True
        round_skill_pending = True
        # [抢占先机]：大回合开始时持有（含龙化的「获得[抢占先机]」）就排立即回合
        preempt_round = {u.uid for u in eng.units.values()
                         if u.alive and eng.statuses.has(u.uid, "抢占先机")}
        return True

    for position, rec in enumerate(actions):
        tag_log(rec.get("index"))
        _flush_identity_sync(eng, observation_ledger, diagnostics)
        where = "第 %s 条记录" % rec.get("index")
        if rec.get("kind") == "representer_event":
            observe_skipped_record(rec, where)
            if window is not None:               # 代表事件（如通灵触发）的灵盾获得并入上一条技能记录的窗口
                for uid, values in _shield_gains(rec).items():
                    window[1].setdefault(uid, []).extend(values)
            # 代表事件自己带 t=4 条目、并且**不是通灵触发**时，也开一个通灵之魂窗口：
            # 不开的话，这条记录之后的满条隐藏增量会落在下一个窗口的 before 里，永远不进 diff
            # （f21-e13 #37→#43、f21-e14-e15 #42→#49 各 2 点，都是 epbi=200209 的大回合开始记录）。
            # 通灵触发的记录刻意不开：它的 t=4 条目是「prob=满条 → proa=0」，窗口值必然含整笔
            # 通灵消耗，而 predicted 按设计排除「通灵消耗」来源，两侧不可比（t29 实测 0/298 命中）。
            # 非触发但**扣了魂**的记录同样不开（N1）：`_psychic_target_deductions` 只在技能记录上
            # 把扣魂补进引擎（它显式只认 skill），代表事件没有补扣，窗口值含扣魂而 predicted 不含
            # ⇒ 必然是一条假失败。当前 95×2 场语料里这类条目 0 条，语料行为不变。
            # 与技能记录同构：先按当前日志长度关掉上一个窗口，再从这条记录开新窗口；
            # 对账照常交给 _close_psychic_soul_window 逐队做（多队都有条目时同一窗口覆盖各队）。
            if (not _has_psychic_consumption(rec, psychic_buffers)
                    and not _has_psychic_deduction(rec, psychic_buffers)
                    and any(_psychic_soul_entries(rec, values["pbid"])
                            for values in psychic_buffers.values())):
                _close_psychic_soul_window(eng, psychic_soul_window, checks["psychic_soul"],
                                           actions, psychic_buffers, len(eng.log),
                                           diagnostics=diagnostics, applied=psychic_deductions)
                psychic_soul_window = (rec, position, len(eng.log),
                                       {"record": rec.get("index"), "path": rec.get("path"),
                                        "round": rec.get("reported_round_number"),
                                        "turn": rec.get("reported_player_round_number"),
                                        "unit": None})
            event = psychics.get(rec.get("index"))
            if event is not None:
                pending_psychic_reports.append({"record": rec.get("index"), "team": event["team"]})
                pending_psychic_events.append((event, where, rec))
            else:
                _sync_targets(eng, rec, diagnostics, where, report_only=report_only)
            # B10：代表事件也可能是某个大回合的首条记录（11-25-13-22 rec 46/47）⇒ 在这里开新大回合
            open_round_at(rec)
            continue
        # 变量名不用 src：replay() 的形参 src 是调用方传入的官方来源（kind == "other" 的倍率兜底要用）
        record_source = rec.get("source")
        if rec.get("kind") != "skill" or not record_source:
            observe_skipped_record(rec, where)
            open_round_at(rec)
            continue
        team, actor = record_source["team_id"], _uid(record_source["team_id"], record_source["fighter_id"])
        rnd, turn = rec.get("reported_round_number"), rec.get("reported_player_round_number")
        regular = bool(rec.get("from_normal_queue"))
        after = _queues(rec)
        ctx = {"record": rec.get("index"), "path": rec.get("path"), "round": rnd, "turn": turn, "unit": actor}
        open_round_at(rec)                       # B10：大回合边界先开（出手者不在输入也照样开回合）
        if actor not in eng.units:
            observe_skipped_record(rec, where)
            diagnostics.append("%s：出手者 %s 不在输入中，跳过整条记录" % (where, actor))
            for target_report in rec.get("targets") or []:
                tn = ((target_report.get("raw") or {}).get("tn") or {})
                if _reported_dodge(target_report):
                    checks["dodge"].skip("出手者不在输入")
            _sync_targets(eng, rec, diagnostics, where, report_only=report_only)
            if after is not None:
                eng.queue.restore(after, team)
            continue
        # 本大回合首条**技能**记录：队列初始化 / 先手方 / begin_turn 都在这里对账（B10 拆分后由边界置位）
        round_start = round_skill_pending
        # 同一单位连续两条技能记录，且它本大回合开始时带[抢占先机] = 该额外回合的后续出手
        # （战报把它们也标成 fbs/常规出手，但不是新回合，不能拿队列首位/回合归属对账；
        # E 系列第 2 轮 R2：e10-b #18/#37、e8 #25、恶 #18）
        continuation = (last_skill[0] == team and last_skill[1] == actor
                        and last_skill[2] == rnd and actor in preempt_round)
        last_skill[:] = [team, actor, rnd]
        extra_turn_first = False
        if round_start:
            round_skill_pending = False
            if not round_opened:
                # 第 1 大回合（或该大回合的首条记录不是技能记录但没有 rnd 的旧数据）：照旧在这里 begin_round
                if prev_side is not None:
                    end_turn_with_psychic_check(prev_side, rec.get("index"))
                first = eng.begin_round(rnd if isinstance(rnd, int) else eng.round + 1)
                round_opened = True
                # [抢占先机]的立即回合排在大回合所有常规回合之前；战报把它的额外出手也写在队首，
                # 首条记录的阵营可能不是先手方。把立即回合并入队列后再与 seqa/seqb 对账。
                preempt_round = {u.uid for u in eng.units.values()
                                 if u.alive and eng.statuses.has(u.uid, "抢占先机")}
            else:
                # 大回合边界已在更早的记录上开过（B10）：这里不再重复 begin_round，只用它的先手方对账
                first = round_first
            preempt = preempt_round
            predicted = eng.queue.snapshot(include_immediate=True)
            if after is None:
                checks["queue_init"].skip("队伍对应未知或缺少队列字段")
            else:
                actual = {t: list(q) for t, q in after.items()}
                if regular:
                    actual[team].insert(0, actor)
                for t in (0, 1):
                    checks["queue_init"].check(predicted[t] == actual[t], dict(ctx, unit="阵营 %d" % t),
                                               actual[t], predicted[t])
                eng.queue.restore(actual, None)
            missing = [u.uid for u in eng.units.values()
                       if u.alive and u.spec["relation"] is None and u.speed is None]
            # 先手观察（A3）：每个大回合的首条技能记录都记一条，不判定、不算一致率
            first_side_rounds.append({"round": rnd, "record": rec.get("index"),
                                      "report_team": team, "engine_team": first,
                                      "sp_top": sp_observation["top"], "sp_tie": sp_observation["tie"],
                                      "preempt": actor in preempt,
                                      "consistent": (None if (sp_observation["top"] is None
                                                              or actor in preempt)
                                                     else sp_observation["top"] == team)})
            if missing:
                checks["first_side"].skip("有主体单位缺少速度面板")
                diagnostics.append("第 %s 大回合先手：按战报 sp 判断为阵营 %s，实际为阵营 %d"
                                   % (rnd, _sp_first(battle.get("team_speeds")), team))
            elif actor in preempt:
                checks["first_side"].skip("大回合首条记录是[抢占先机]额外回合，先手方以常规队列为准")
            else:
                checks["first_side"].check(first == team, ctx, team, first,
                                           sp_prediction=_sp_first(battle.get("team_speeds")),
                                           sp_top=sp_observation["top"], sp_tie=sp_observation["tie"])
            eng.queue.last_side = team
            turns[team], prev_side = turn, team
            if isinstance(turn, int):
                eng.queue.turns[team] = turn
            eng.turn = turn if isinstance(turn, int) else eng.turn
            eng.begin_turn(team, actor if actor in eng.units else None, opener="regular")
            if eng.queue.immediate:
                eng.queue.immediate.clear()
        elif turn != turns.get(team):
            if prev_side is not None:
                end_turn_with_psychic_check(prev_side, rec.get("index"))
            side = eng.queue.next_side()
            if continuation:
                # 战报里同阵营同一单位的连续两条记录（[抢占先机]额外回合的第二段等）：
                # 引擎按「一方一个完整回合」交替，这里不比较回合归属（E 系列第 2 轮 R2，恶 #18）
                checks["turn_side"].skip("同一完整回合内的后续出手（战报同阵营连续回合）")
            else:
                checks["turn_side"].check(side == team, ctx, team, side)
            extra_turn_first = False
            if eng.queue.immediate:
                # immediate 是 (阵营, uid, advance) 三元组（order.TurnQueue.grant_now）；
                # 这里只关心「是不是该方该单位的立即回合」，第三位 advance 与重放无关。
                side0, uid0, _advance0 = eng.queue.immediate.pop(0)
                extra_turn_first = not regular and side0 == team and uid0 == actor
            else:
                eng.queue.forced = None          # 非立即完整回合已消耗预测的强制回合
            eng.queue.last_side = team
            turns[team], prev_side = turn, team
            if isinstance(turn, int):
                eng.queue.turns[team] = turn
            eng.turn = turn if isinstance(turn, int) else eng.turn
            opener = "额外完整回合（战报）" if extra_turn_first else "regular"
            eng.begin_turn(team, actor if actor in eng.units else None, opener=opener)
        _close_shield_window(eng, window, checks["shield"])
        window = None
        # 与灵盾同口径：战报把完整回合结束的变化记在结束该回合的那条记录里，引擎在处理下一条记录时才触发回合末，
        # 所以上一条记录的窗口在这里（回合末处理之后）关闭，本条窗口从这里开始。
        # 目标侧扣魂（t19）在窗口关闭时补：那里能看到「引擎自己扣了多少」，只补没被解释掉的差额。
        _close_psychic_soul_window(eng, psychic_soul_window, checks["psychic_soul"],
                                   actions, psychic_buffers, len(eng.log),
                                   diagnostics=diagnostics, applied=psychic_deductions)
        psychic_soul_window = (rec, position, len(eng.log), dict(ctx))
        miracle_seg = None
        if last_closed is not None and not (not regular and not extra_turn_first and (
                actor, rec.get("skill_id")) == last_closed):
            last_closed = None
        if miracle_run is not None:
            if (not regular and not extra_turn_first and actor == miracle_run["uid"]
                    and rec.get("skill_id") == miracle_run["sid"]):
                miracle_seg = (miracle_run["names"][miracle_run["index"]], miracle_run["index"],
                               len(miracle_run["names"]))
                miracle_run["index"] += 1
            else:
                # 战报里的段数少于引擎的段序：记诊断并结束段串，本条按普通记录处理
                diagnostics.append("%s：奇迹连打段数与战报不一致（引擎 %d 段，战报缺少第 %d 段）"
                                   % (where, len(miracle_run["names"]), miracle_run["index"] + 1))
                eng.close_miracle_chain(miracle_run["uid"])
                miracle_run = None
        pred_extra = eng.peek_extra()[0]
        # 观察同步：t=1/t=6 的元数据只登记与对照，不驱动引擎的变身钩子（规格 C2 / T08）
        _apply_identity_observation(eng, rec, observation_ledger, diagnostics, where,
                                   report_only=report_only)
        if miracle_seg is not None:
            checks["extra_action"].skip("奇迹连打的后续段")
            extra_kind = "奇迹连打"
        else:
            if extra_turn_first:
                checks["extra_action"].skip("额外完整回合首次出手")
            elif continuation:
                # 同一完整回合内的后续出手（[抢占先机]额外回合的第二段等）：战报把它标成 fbs/常规出手，
                # 但它不是「新回合的额外出手」（E 系列第 2 轮 R2/R6：e8 #25）
                checks["extra_action"].skip("同一完整回合内的后续出手")
            elif pred_extra is None and (regular or not _handled(eng, actor)):
                checks["extra_action"].skip("无预测的常规出手" if regular else "未建模")
            else:
                expected_extra = None if regular else actor
                checks["extra_action"].check(pred_extra == expected_extra, ctx, expected_extra, pred_extra)
            extra_kind = None if regular or extra_turn_first else "未知"
            if not regular and not extra_turn_first and pred_extra == actor:
                extra_kind = eng.take_extra()[1]
                if extra_kind.startswith(REPEAT_PREFIX):     # 队列里是「连续出手:类别[:名称]」，引擎按名称区分跟随出手/随从超杀
                    parts = extra_kind[len(REPEAT_PREFIX):].split(":", 1)
                    extra_kind = parts[1] if len(parts) > 1 else "连续出手"
            elif not extra_turn_first:
                eng.clear_extra()                    # 与战报不符：清空，不把错误带到后面的记录
        before = eng.queue.snapshot()
        u = eng.units[actor]
        if regular:
            if round_start:
                checks["regular_actor"].skip("大回合首次出手（队列由本条还原）")
            elif continuation:
                checks["regular_actor"].skip("同一完整回合内的后续出手（战报标为常规出手但不出队）")
            elif after is None:
                checks["regular_actor"].skip("队伍对应未知或缺少队列字段")
            else:
                head = before[team][0] if before[team] else None
                checks["regular_actor"].check(head == actor, ctx, actor, head)
        skills = {k: eng.skill_for(u, k) for k in ("normal", "ultimate")}   # 变身为契约精灵时是契约的技能
        sid = rec.get("skill_id")
        kind = ("normal" if sid == skills["normal"]["id"] else
                "ultimate" if sid == skills["ultimate"]["id"] else "other")
        book = u.spec.get("skill_book") or {}
        in_book = kind == "other" and str(sid) in book
        if in_book:
            skill = book[str(sid)]
            kind = skill.get("kind_hint") or "other"
        else:
            skill = skills[kind] if kind != "other" else _resolve_other_skill(sid, eng, src)
        # 官方非攻击/未知类别不能因匹配到常规槽位就变成普攻/超杀。
        # 缺表的旧输入仍按原技能位重放；倍率与目标骨架不由分类生成。
        official_non_attack = ("kind_hint" in skill and skill["kind_hint"] is None
                               and ("skill_class" not in skill or skill["skill_class"] is not None))
        if official_non_attack:
            kind = "other"
        # 同本体皮肤技能槽归一（Wave 17 P0-1）：战报技能号属于「同一本体的其它皮肤/形态种族」的技能槽时，
        # 按那个槽归好**执行**类别（技能骨架仍由 _resolve_other_skill 按 sid 取，不改任何单位 spec）。
        # 变身期（[变身契约]/[变身]）不归类：那期间技能已按来源单位走，套回本体皮肤槽反而会归错。
        # 口径 A/B（Phase 2 实测，32 场 PVP 重放 19 模块合计）：只改执行类别 = 9265/12487，
        # skill_choice 504/517 与基线逐位相同；直接把 kind 改成技能槽 = 9269/12497，但 skill_choice
        # 509/523（分子 +5、分母 +6，命中率 97.49%→97.32%）⇒ 按「不造成 skill_choice 回退」取前者。
        # 95 场复盘两种口径都是 55050/61454。
        exec_kind = kind
        if (kind == "other" and not official_non_attack
                and _sibling_skill_allowed(eng, u.uid)):
            sibling = _sibling_skill_kind(u, sid, src)
            if sibling:
                exec_kind = sibling
        if miracle_seg is not None:
            skill = miracle_rules.build_segment_skill(skill, miracle_seg[0])
        if miracle_seg is not None:
            checks["skill_choice"].skip("奇迹连打的后续段")
        elif not regular:
            checks["skill_choice"].skip("额外出手")
        elif kind == "other":
            checks["skill_choice"].skip("其他技能")
        else:
            pred = eng.choose_kind(u)
            checks["skill_choice"].check(pred == kind, dict(ctx, vigour=u.vigour), kind, pred)
        hits = _hits(rec, eng, diagnostics, where, report_only=report_only)
        for target_report in rec.get("targets") or []:
            tn = ((target_report.get("raw") or {}).get("tn") or {})
            target_uid = _uid(target_report.get("team_id"), target_report.get("fighter_id"))
            if _reported_dodge(target_report) and target_uid not in eng.units:
                checks["dodge"].skip("目标不在输入")
        damage_hits = [hit for hit in hits if not (hit["segments"] and hit["segments"][0].get("dodge"))]
        reported_hit_count = _reported_hit_count(rec)
        if miracle_seg is not None:
            checks["target"].skip("奇迹连打的后续段")
        elif not regular:
            checks["target"].skip("额外出手")
        elif len(damage_hits) != 1:
            checks["target"].skip("非单一伤害目标")
        else:
            pred = eng.pick_target(u, skill, report=False)   # 与独立运行同一口径：集中、隐身、技能选目标规则
            checks["target"].check(pred == damage_hits[0]["uid"], ctx, damage_hits[0]["uid"], pred)
        log_start = len(eng.log)
        # 战报在后面记录里给出复活后的生命（同记录阵亡、下一条记录复活并连携出手，E 系列第 2 轮 R6：
        # e5 #10/#26/#40 的夏因神使）：执行前先按战报生命同步，避免把已复活的出手当成死亡跳过。
        reported_actor_hp = _num(((rec.get("raw") or {}).get("cn") or {}).get("ahp"))
        if not u.alive and reported_actor_hp is not None and reported_actor_hp > 0:
            eng.sync_unit(actor, hp=reported_actor_hp)
        # 无法行动（[灵力枷锁]/[无法行动]）：战报仍有一条 ses=-1 的出手记录，但整次出手不结算
        # （无伤害、无出手后效果、不扣气势；E 系列第 2 轮 R7：e5 #63，14 场 23/23 条 ses=-1 都吻合）。
        servant_action = extra_kind in ("跟随出手", "随从超杀") and eng._is_servant(u)
        # 本条 bd 的无法行动状态（灵力枷锁 40099）：引擎没建模到来源时执行前临时挂上让空放对齐，
        # 判定后立刻摘掉——真机 ad 就清除，留着会污染下一条。f21-e13 记录 22/59 即此类（ses=-1 共 108 次全同现）。
        _bd_synced = []
        if u.alive and not eng.statuses.has(actor, "灵力枷锁") and not eng.statuses.has(actor, "无法行动"):
            for _bd_name in _actor_bd_no_action(rec, actor):
                eng.add_status(actor, Status(_bd_name, "战报bd同步"), "战报bd同步")
                _bd_synced.append(_bd_name)
        skipped_action = eng._skip_action(actor) if u.alive else False
        for _bd_name in _bd_synced:
            eng.remove_status(actor, _bd_name, "战报bd同步")
        # 战报同格异灵是生命为 0 的神使，跟随本体的额外出手照常执行
        executed = (u.alive or servant_action) and not skipped_action
        execution_segments = []
        dodge_targets = [h["uid"] for h in hits
                         if h["segments"] and h["segments"][0].get("dodge")]
        dodge_observation_start = len(dodge_observed_targets)
        immune_observation_start = len(immune_observed_segments)
        for h in hits:
            target = eng.units[h["uid"]]
            segments = [dict(segment) for segment in h["segments"]]
            applied_values = [segment["value"] for segment in segments]
            # 战报最后记录目标死亡且首段已足以击杀时，合计伤害放在唯一能结算的引擎事件上。
            # 后续战报段仍保留为独立样本，但引擎目标死亡后不会再产生事件。
            if (len(segments) > 1 and h["killed"] and target.alive and applied_values
                    and applied_values[0] >= target.hp + target.shield
                    and not eng.statuses.has(target.uid, "死亡复生")):
                applied_values[0] = sum(applied_values)
            for segment, applied_value in zip(segments, applied_values):
                execution_segments.append((h["uid"], segment, applied_value))
        if skipped_action:
            diagnostics.append("%s：出手者 %s 处于无法行动状态，本条不结算（空放）" % (where, actor))
            _note_ses_mismatch(rec, where, diagnostics, skipped_action=True)
        elif not executed:
            diagnostics.append("%s：出手者 %s 在同步状态下已死亡，本条不执行" % (where, actor))
        else:
            _note_ses_mismatch(rec, where, diagnostics, skipped_action=False)
            # 重放按战报同步随机选人（规格 2.3）：本条记录「结算后」出现的状态获得挂到引擎上，
            # 服务于这些状态的随机选择器直接取战报的获得者，不消耗引擎随机数；执行完立刻清掉
            eng.report_status_gains = _report_status_gains(rec)
            eng.report_status_record = rec.get("index")
            chain_segment = miracle_seg
            if chain_segment is None and kind == "ultimate":
                # 超杀且持有奇迹：本条是段串的第 1 段（段序 = 引擎的释放顺序表里本单位持有的奇迹）
                eng.prepare_action(u)
                names = eng.miracle_plan(u)
                if names and last_closed == (actor, sid) and not regular:
                    # 战报段数多于引擎段序：多出的记录按普通出手执行，不再开新的段串
                    diagnostics.append("%s：奇迹连打段数多于战报前一串（引擎 %d 段）" % (where, len(names)))
                    last_closed = None
                    names = []
                if names:
                    miracle_run = {"uid": actor, "sid": sid, "names": names, "index": 1}
                    chain_segment = (names[0], 0, len(names))
                    skill = miracle_rules.build_segment_skill(skill, names[0])   # 倍率检查按段骨架
            eng.execute(
                u, exec_kind, skill,
                targets=[uid for uid, segment, value in execution_segments],
                judgments=[{"critical": segment["critical"], "block": segment["block"],
                            "dodge": segment.get("dodge", False),
                            "immune_reported": segment.get("immune_reported"),
                            "segment_index": segment.get("segment_index")}
                           for uid, segment, value in execution_segments],
                applied=[value for uid, segment, value in execution_segments],
                from_queue=regular, extra=extra_kind, target_count=reported_hit_count,
                miracle_segment=chain_segment)
            if miracle_run is not None and miracle_run["index"] >= len(miracle_run["names"]):
                eng.close_miracle_chain(miracle_run["uid"])   # 段串的最后一段执行完：结束串（整串消耗的效果在此结算）
                last_closed = (miracle_run["uid"], miracle_run["sid"])
                miracle_run = None
            eng.report_status_gains = None
            eng.report_status_record = None
            diagnostics.extend(eng.report_status_sync_notes)
            del eng.report_status_sync_notes[:]
        observed = Counter(uid for uid, expected in dodge_observed_targets[dodge_observation_start:]
                           if expected is True)
        for uid in dodge_targets:
            if observed[uid]:
                observed[uid] -= 1
            else:
                checks["dodge"].skip("出手者已死亡" if not executed else "目标已死亡或未执行")
        immune_observed = Counter(immune_observed_segments[immune_observation_start:])
        for uid, segment, _value in execution_segments:
            key = (uid, segment.get("segment_index"))
            if immune_observed[key]:
                immune_observed[key] -= 1
            else:
                checks["immune"].skip("出手者已死亡" if not executed else "目标已死亡或未执行")
        dkey = "damage_single" if len(damage_hits) == 1 else "damage_multi"
        damage_events = [e for e in eng.log[log_start:]
                         if e.get("type") == "伤害" and e.get("damage_type") == "直接"]
        events_by_target = {}
        for event in damage_events:
            events_by_target.setdefault(event.get("target"), []).append(event)
        for h in hits:
            segments = h["segments"]
            if segments and segments[0].get("dodge"):
                for _segment in segments:
                    checks[dkey].skip("闪避")
                continue
            target_events = events_by_target.get(h["uid"], [])
            segment_count = len(segments)
            event_count = len(target_events)
            mismatch = event_count != segment_count
            mismatch_reason = "段数不一致（战报 %d 段，引擎 %d 段）" % (segment_count, event_count)
            for i, segment in enumerate(segments):
                event = target_events[i] if not mismatch else None
                p = event.get("predicted") if event is not None else None
                rng = event.get("range") if event is not None else None
                kill_unscaled = False
                if segment["killed"] and event is not None:
                    components = event.get("components") or {}
                    final_factor = _num(components.get("final_factor"))
                    unscaled = event.get("unscaled_predicted")
                    if final_factor is not None and final_factor < 1 and unscaled is not None:
                        p = unscaled
                        rng = event.get("range_unscaled")
                        kill_unscaled = True
                if mismatch:
                    skip_reason = mismatch_reason
                elif kind == "other" and not in_book:
                    skip_reason = "其他技能"
                elif skill["multiplier"] is None and skill.get("split_total") is None:
                    skip_reason = "技能倍率未知"
                elif p is None:
                    skip_reason = "缺少面板"
                else:
                    skip_reason = None
                    checks[dkey].check(p == segment["value"], ctx, segment["value"], p,
                                       target=h["uid"], critical=segment["critical"],
                                       block=segment["block"],
                                       ratio=round(segment["value"] / p, 4) if p else None,
                                       range=rng)
                    if rng is not None:
                        checks["damage_range"].check(rng[0] <= segment["value"] <= rng[1], ctx,
                                                     segment["value"], p, target=h["uid"], range=rng)
                if skip_reason is not None:
                    checks[dkey].skip(skip_reason)
                if not executed:
                    continue
                actor_spec = unit_specs.get(actor)
                target_spec = unit_specs.get(h["uid"])
                notes = list(event.get("notes") or []) if event is not None else []
                if kill_unscaled:
                    notes.append("击杀：战报记录未乘最终减伤")
                damage_samples.append({
                    "battle_id": battle.get("battle_id"),
                    "action_index": rec.get("index"),
                    "round": rec.get("reported_round_number"),
                    "actor": actor,
                    "actor_race": actor_spec.get("race_id") if actor_spec else None,
                    "actor_name": actor_spec.get("name") if actor_spec else None,
                    "target": h["uid"],
                    "target_race": target_spec.get("race_id") if target_spec else None,
                    "target_name": target_spec.get("name") if target_spec else None,
                    "skill_id": sid,
                    "skill_kind": kind,
                    "regular": regular,
                    "hits_in_action": len(hits),
                    "segment": i,
                    "segments": segment_count,
                    "actual": segment["value"],
                    "instant_roll": event.get("instant_roll") if event is not None else None,
                    "critical": segment["critical"],
                    "block": segment["block"],
                    "capped": segment["capped"],
                    "predicted": p if event is not None else None,
                    "range": rng,
                    # P0-2 取证观测（只读、不驱动任何判定）：用真机值反解「本次实际生效的随机增伤」，
                    # 供「随机增伤区间/来源是否齐全」的批量台账使用。区间退化（上下界相等）或无区间时记 None。
                    # 口径：range 两端是「随机增伤取 ll / hh 各算一次」的结果，同一条乘区链线性可分，
                    # 故 rand = ll + (actual - r0) / (r1 - r0) × (hh - ll)。
                    "random_up_observed": _observed_random_up(rng, segment["value"]),
                    "kill_unscaled": kill_unscaled,
                    "notes": notes,
                    "skip": skip_reason,
                    "components": event.get("components") if event is not None else None,
                })
        cn = (rec.get("raw") or {}).get("cn") or {}
        window = (dict(ctx), _shield_gains(rec), log_start)
        actual_v = _num(cn.get("avg"))
        if actual_v is None:
            checks["vigour"].skip("战报缺少该值")
        elif not u.alive:
            checks["vigour"].skip("出手者已死亡")
        else:
            checks["vigour"].check(u.vigour == actual_v, ctx, actual_v, u.vigour)
        if after is not None:
            expected = {t: list(q) for t, q in before.items()}
            if regular and not continuation and actor in expected[team]:
                expected[team].remove(actor)
            dead = _died(rec, actor)
            expected = {t: [x for x in q if x not in dead] for t, q in expected.items()}
            if expected != after:
                removed, added = [], []
                for t in (0, 1):
                    removed += list((Counter(expected[t]) - Counter(after[t])).elements())
                    added += list((Counter(after[t]) - Counter(expected[t])).elements())
                unexplained.append(dict(ctx, removed=removed, added=added))
        _apply_identity_observation(eng, rec, observation_ledger, diagnostics, where, phase=2,
                                    report_only=report_only)
        _apply_identity_observation(eng, rec, observation_ledger, diagnostics, where, phase=None,
                                    report_only=report_only)
        _sync(eng, actor, cn, diagnostics, where, report_only=report_only, record=rec.get("index"))
        _sync_targets(eng, rec, diagnostics, where, report_only=report_only)
        if after is not None:
            eng.queue.restore(after, eng.queue.last_side)
    if miracle_run is not None:
        diagnostics.append("奇迹连打段数与战报不一致（引擎 %d 段，战报只有 %d 段）"
                           % (len(miracle_run["names"]), miracle_run["index"]))
        eng.close_miracle_chain(miracle_run["uid"])
        miracle_run = None
    apply_reported_psychics(None)               # 战斗在代表事件后结束、之后没有回合末：收尾时补执行暂存的通灵
    _close_shield_window(eng, window, checks["shield"])
    _close_psychic_soul_window(eng, psychic_soul_window, checks["psychic_soul"],
                               actions, psychic_buffers, len(eng.log),
                               diagnostics=diagnostics, applied=psychic_deductions)
    tag_log(None)                                # 收尾阶段（暂存的通灵、最后一条记录的回合末）仍记在最后一条记录上
    # 身份变化观察的「引擎已执行」判定放在整场结束后：引擎的变身事件是它自己写的，
    # 只有全量日志都在、记录号也打完标签，才能按「单位 + 目标身份 + 记录窗口」可靠配对（B7）。
    _flush_identity_sync(eng, observation_ledger, diagnostics)
    _reconcile_identity_observations(eng, observation_ledger, diagnostics)
    # 先手方观察（A3）：sp 明细 + 每个大回合的对照，只作观察字段（不是 check，不改一致率）
    compared = [item for item in first_side_rounds if item["consistent"] is not None]
    first_side_observations = dict(sp_observation,
                                   rounds=first_side_rounds,
                                   comparable=len(compared),
                                   consistent=len([item for item in compared if item["consistent"]]))
    return {"status": "诊断（对照模式）", "battle_id": battle.get("battle_id"),
            "checks": [checks[k].result() for k, _ in CHECKS],
            "damage_samples": damage_samples,
            # 观察同步与预测分开：这些是「按战报同步的元数据」，没有预测能力的项记为未验证
            "observation_sync": _observation_result(observation_ledger),
            # 结构化协议诊断（独立于预测，也不插进 log）：ses 解释、显示串、身份变化 before/after
            "protocol_diagnostics": protocol_diagnostics(battle, execute_table,
                                                         observation_ledger["events"]),
            "psychic_events": [dict(e, record=r["index"]) for r, e in
                               ((rec, psychics.get(rec.get("index"))) for rec in battle.get("actions") or [])
                               if e is not None and e.get("unit") is not None],
            # 战报「目标侧扣魂」（t=4、玩家层目标、vc<0）落到引擎魂条的明细（t19）：
            # amount = 战报给的值、applied = 实际扣掉的（魂不够时小于 amount，另见 diagnostics）
            "psychic_deductions": psychic_deductions,
            "unexplained_queue_changes": unexplained[:MAX_DIFFS], "unexplained_count": len(unexplained),
            # B9：战报 cts 外单位的聚合登记（不进 unexplained、不进任何一致率；未登记的未知 uid 照旧写诊断）
            "known_report_only_units": report_only.result(),
            "known_report_only_count": sum(item["times_seen"] for item in report_only.result()),
            "diagnostics": diagnostics, "unsupported_count": len(eng.unsupported_list),
            "team_speeds": battle.get("team_speeds"),
            # 先手方的观察字段（不是 check）：玩家层 sp 明细与逐大回合对照，语义待证（U13）
            "first_side_observations": first_side_observations, "log": eng.log}


def _rate(c):
    return round(c["matched"] / c["checked"], 4) if c["checked"] else None


def _skipped_text(skipped):
    return "；".join("%s %d" % (k, v) for k, v in sorted(skipped.items())) or "—"


def _ses_text(ses):
    """ses 解释的一句话：缺表、未登记、非法值都照实写，不猜含义。"""
    if not isinstance(ses, dict):
        return "没有 ses 解释（只保留原码）"
    if ses.get("known"):
        type_name = ses.get("type_name")
        return "解释：%s（type=%r%s，effect_id=%r）" % (
            ses.get("name"), ses.get("type"), "" if not type_name else " %s" % type_name,
            ses.get("effect_id"))
    return ses.get("source") or "只保留原码，不猜含义"


def _identity_block_text(block):
    if not isinstance(block, dict):
        return "—"
    parts = ["%s=%r" % (key, block[key])
             for key in ("race_id", "face_id", "normal_skill_id", "effective_super_skill_id",
                         "race_type_ids", "trans_from_race_id") if key in block]
    return "，".join(parts) or "—"


def _first_side_observation_text(lines, observation):
    """先手方观察（A3）：sp 明细 + 逐大回合对照；一句话写明「属推断、不改判定」。"""
    if not isinstance(observation, dict):
        return
    totals = observation.get("totals") or {}
    if not totals:
        return
    total_text = "、".join("队伍 %s sp %s" % (team, totals[team]) for team in sorted(totals, key=str))
    if observation.get("tie"):
        head = "sp 平手（%s）" % total_text
    elif observation.get("top") is None:
        head = "sp 缺值，不给顶队（%s）" % total_text
    else:
        head = "sp 顶队 队伍 %s（%s）" % (observation["top"], total_text)
    compared = observation.get("comparable") or 0
    consistent = observation.get("consistent") or 0
    lines.append("先手方观察（只是观察，不改判定）：%s；与战报首手方一致 %d/%d；%s"
                 % (head, consistent, compared, observation.get("note") or SP_OBSERVATION_NOTE))


def _protocol_text(lines, protocol, limit=20):
    """replay.txt 里可读的协议诊断段：ses 解释、状态显示串、身份变化（含 before/after）。"""
    records = [entry for entry in protocol.get("records") or []
               if isinstance(entry, dict) and entry.get("has_diagnostics")]
    if not records:
        return
    lines += ["", "协议诊断（%s）：" % protocol.get("observation_label", "战报观察，不计入预测一致率"),
              "  SkillExecuteXML：%s" % protocol.get("skill_execute_source")]
    for entry in records[:limit]:
        lines.append("  第 %s 条记录（%s；单位 %s；技能 %r）：ses 原值 %r；%s" % (
            entry.get("record"), entry.get("path"), entry.get("unit") or "未定位",
            entry.get("skill_id"), entry.get("execute_code"), _ses_text(entry.get("skill_execute"))))
        for group in entry.get("display_buffs") or []:
            for item in group.get("items") or []:
                lines.append("    状态显示串 %s（%s %s）：原值 %r → %s%s" % (
                    group.get("path"), group.get("role") or "角色未确认",
                    group.get("target_uid") or "目标 UID 缺失", item.get("raw"),
                    "未知显示类型" if not item.get("display_type_known")
                    else (item.get("display_type_name") or "显示类型未解析"),
                    "；buffId %r；其余段 %r" % (item.get("buff_id"), item.get("rest") or [])))
        for event in entry.get("identity_changes") or []:
            lines.append("    身份变化 %s（%s；%s；时机 %s %s）：before %s → after %s" % (
                event.get("path"), event.get("unit") or "单位未定位",
                event.get("role") or "角色未确认", event.get("timing_name") or "未确认",
                "已确认" if event.get("timing_confirmed") else "未确认",
                _identity_block_text(event.get("before")), _identity_block_text(event.get("after"))))
            if event.get("unit_note"):
                lines.append("      %s" % event["unit_note"])
            if event.get("subject_note"):
                lines.append("      %s" % event["subject_note"])
    counts = protocol.get("counts") or {}
    if len(records) > limit:
        lines.append("  ……其余 %d 条带诊断的记录从略（完整内容见 replay.json 的 protocol_diagnostics）"
                     % (len(records) - limit))
    lines.append("  以上均为战报观察（ses 已知 %d / 未知 %d / 非法 %d；显示串 %d 条；身份变化 %d 条）；"
                 "%s" % (counts.get("ses_known", 0), counts.get("ses_unknown", 0),
                         counts.get("ses_illegal", 0), counts.get("display_buff_items", 0),
                         counts.get("identity_changes", 0), protocol.get("dimensions_note", "")))
    # 字段口径块（A4）：死字段 / 同名不同义 / 缺段 / 缺省方向，只说明不改变行为
    fields = [item for item in protocol.get("protocol_fields") or [] if isinstance(item, dict)]
    if fields:
        lines.append("  字段口径（不改变行为）：")
        for item in fields:
            lines.append("    %s（%s）：%s" % (item.get("name"), item.get("status"), item.get("text")))


def replay_text(result):
    lines = ["奥奇传说战报逐步重放（%s）：战报 %s" % (result["status"], result.get("battle_id")),
             "每一步按战报执行并同步，各模块的一致率互不连带；这不是独立预测。",
             "", "模块 | 一致/检验 | 一致率 | 跳过"]
    for c in result["checks"]:
        rate = _rate(c)
        lines.append("%s | %d/%d | %s | %s" % (c["name"], c["matched"], c["checked"],
                                              "—" if rate is None else "%.1f%%" % (rate * 100),
                                              _skipped_text(c["skipped"])))
    lines.append("待解释的队列变化：%d 条" % result["unexplained_count"])
    lines.append("未实现机制记录：%d 处" % result["unsupported_count"])
    known_units = result.get("known_report_only_units") or []
    if known_units:
        lines.append("战报 cts 外单位（已登记，只聚合、不进 unexplained 与一致率）：%d 个" % len(known_units))
        for item in known_units:
            lines.append("  %s：遇到 %d 次（%s），登记记录 %s，归类 %s"
                         % (item.get("uid"), item.get("times_seen"),
                            "；".join("%s %d" % (k, v) for k, v in (item.get("channels") or {}).items()) or "—",
                            item.get("registered_records"), item.get("reason")))
    observed = result.get("observation_sync") or {}
    if observed.get("events"):
        lines.append("观察同步（按战报同步的元数据，不计入一致率）：%d 条，其中重复记录幂等跳过 %d 条；"
                     "引擎已有变身事件对应 %d 条，无预测能力 %d 条"
                     % (len(observed["events"]), observed.get("duplicate_skipped", 0),
                        observed.get("engine_morph_matched", 0), observed.get("unpredicted", 0)))
        for entry in observed["events"][:5]:
            lines.append("  第 %s 条记录（%s，%s）：%s，时机 %s（%s），引擎变身 %s"
                         % (entry.get("record"), entry.get("unit"), entry.get("kind"),
                            entry.get("path"), entry.get("timing_name") or "未确认",
                            "已确认" if entry.get("timing_confirmed") else "未确认",
                            "有" if entry.get("engine_morph") else "无"))
    # 先手方的观察字段（A3）：玩家层 sp，只作观察；语义待证（U13），不进一致率
    _first_side_observation_text(lines, result.get("first_side_observations"))
    # 协议诊断（ses 解释、状态显示串、身份变化 before/after）：与预测分开，空时不刷行
    _protocol_text(lines, result.get("protocol_diagnostics") or {})
    for c in result["checks"]:
        if not c["differences"]:
            continue
        lines += ["", "【%s】前 %d 条差异" % (c["name"], min(5, len(c["differences"]))) ]
        for d in c["differences"][:5]:
            extra = {k: v for k, v in d.items()
                     if k not in ("record", "path", "round", "turn", "unit", "expected", "predicted")}
            lines.append("  第 %s 条记录（大回合 %s，本方回合 %s，%s）：战报 %s，预测 %s %s" % (
                d["record"], d["round"], d["turn"], d["unit"], d["expected"], d["predicted"], extra or ""))
    if result["unexplained_queue_changes"]:
        lines += ["", "【待解释的队列变化】前 5 条"]
        for d in result["unexplained_queue_changes"][:5]:
            lines.append("  第 %s 条记录（%s 出手）：出队 %s，入队 %s" % (
                d["record"], d["unit"], d["removed"] or "无", d["added"] or "无"))
    if result["diagnostics"]:
        lines += ["", "诊断："] + ["  " + x for x in result["diagnostics"]]
    return "\n".join(lines) + "\n"


def _merge_report_only(results):
    """多场汇总：把每场的 known_report_only_units 按 uid 合并（次数相加、记录号按场保留）。"""
    merged = {}
    for result in results:
        for item in result.get("known_report_only_units") or []:
            uid = item.get("uid")
            if not uid:
                continue
            slot = merged.setdefault(uid, {"uid": uid, "team_id": item.get("team_id"),
                                          "times_seen": 0, "channels": {}, "reason": item.get("reason"),
                                          "records_seen": [], "counted_in_unexplained": False,
                                          "counted_in_consistency": False})
            slot["times_seen"] += item.get("times_seen") or 0
            for key, value in (item.get("channels") or {}).items():
                slot["channels"][key] = slot["channels"].get(key, 0) + value
            for record in item.get("records_seen") or []:
                if record not in slot["records_seen"]:
                    slot["records_seen"].append(record)
    return [merged[uid] for uid in sorted(merged, key=_uid_sort_key)]


def summarize(results):
    total = {}
    for r in results:
        for c in r["checks"]:
            t = total.setdefault(c["key"], {"key": c["key"], "name": c["name"], "checked": 0, "matched": 0,
                                            "skipped": {}})
            t["checked"] += c["checked"]
            t["matched"] += c["matched"]
            for k, v in c["skipped"].items():
                t["skipped"][k] = t["skipped"].get(k, 0) + v
    return {"battles": [{"battle_id": r.get("battle_id"), "rates": {c["key"]: _rate(c) for c in r["checks"]}}
                        for r in results],
            "checks": [total[k] for k, _ in CHECKS if k in total],
            "unexplained_count": sum(r["unexplained_count"] for r in results),
            # B9：多场汇总时把 cts 外单位按 uid 合并（只聚合，不进一致率）
            "known_report_only_units": _merge_report_only(results),
            "known_report_only_count": sum(r.get("known_report_only_count") or 0 for r in results)}


def summary_text(summary):
    lines = ["奥奇传说战报逐步重放汇总：%d 场（诊断，不是独立预测）" % len(summary["battles"]),
             "", "模块 | 一致/检验 | 一致率 | 跳过"]
    for c in summary["checks"]:
        rate = _rate(c)
        lines.append("%s | %d/%d | %s | %s" % (c["name"], c["matched"], c["checked"],
                                              "—" if rate is None else "%.1f%%" % (rate * 100),
                                              _skipped_text(c["skipped"])))
    lines.append("待解释的队列变化：%d 条" % summary["unexplained_count"])
    known_units = summary.get("known_report_only_units") or []
    if known_units:
        lines.append("战报 cts 外单位（已登记，只聚合）：%s"
                     % "；".join("%s×%d" % (item.get("uid"), item.get("times_seen"))
                                for item in known_units))
    names = [n for _, n in CHECKS]
    lines += ["", "每场一致率：战报 | " + " | ".join(names)]
    for b in summary["battles"]:
        lines.append("%s | %s" % (b["battle_id"], " | ".join(
            "—" if b["rates"].get(k) is None else "%.0f%%" % (b["rates"][k] * 100) for k, _ in CHECKS)))
    return "\n".join(lines) + "\n"
