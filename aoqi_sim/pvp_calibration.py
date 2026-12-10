# -*- coding: utf-8 -*-
"""真实 PVP 配对校准集（Phase 3 子任务三）：样本 Schema、存储、量化评估与「以战养战」错判归因。

本模块只放纯函数与一个轻量存储类：

- 不读写仓库数据目录（CalibrationStore 只在 add() 时惰性创建调用方给的根目录）；
- 不 import 引擎（实时引擎路径惰性 import，缺失时降级成警告，不崩）；
- 不修改任何插件 status（诊断只读 plugins.py 的 load_dir 结果）。

样本 Schema（SCHEMA_VERSION = 1）
--------------------------------
必填：

- scene：arena（经典竞技场）/ rank（排位赛）/ legend（传奇竞技场）。
- attacker_formation_code：我方阵型代码，AQ…LEGEND。合法时用
  aoqi_client.formation_code.decode 做一次真实解码校验（能 import 且非空时才校验；
  import 失败只查首尾格式）。
- actual_winner：实战胜负，规范化为 0（我方胜）/ 1（敌方胜）。接受与归一规则见
  normalize_winner：整数 0/1、浮点 0.0/1.0、字符串 "0"/"1"、
  英文 "attacker"/"defender"、中文 "我方"/"敌方"/"攻方"/"守方"/"攻击方"/"防守方"
  （大小写与首尾空白不敏感）。其他值（2、-1、"x"、布尔）一律报错。
- defender：对手信息 dict。defense_buff（排位防御之力，也就是官方 bi）必须是
  None 或 1~9999 的整数；bi 可以写在 defender 里或样本顶层，导入时统一归一到
  defender.defense_buff（两处同时给且不一致时报错）。对手单位（units / records /
  cf.ps）、原始消息（cf.tsd）与可选 xzdl（极限战斗力，用于 24 强敌限制）等字段
  原样保留、只做归因与指纹，不做额外校验。

可选：

- sample_id：不写时按内容指纹生成 "pvp-<fingerprint>"；显式给定时原样保留。
- recorded_at：ISO 时间字符串；不写时导入补当前时间。不参与指纹。
- tags：字符串列表；notes：字符串；两者都不参与指纹。
- attacker_lineup：我方阵容的解析后描述（units 里每项带 race_id、
  hero/heroes 与 element_skill），只用于归因提取，不用于引擎。只写必填的
  attacker_formation_code 时，归因会自己用 formation_code.decode 解出 `ps[].r`
  与解码结果里可能带的英雄技/元能技。`defender` 的种族号在记录的 `r` 上、
  守阵英雄技在 `cf.hs`、元能技在 `cf.tsd`（真实 opponents.py / live.py 形状）。
- attacker_roster_path：我方背包 JSON 路径（引擎路径用，格式同 roster_main 输出，
  顶层 pets 列表）。
- real_battle_path / real_battle：真实战报路径 / 内嵌战报（actions 列表，
  形状同 aoqi_client.battle_report 的检查结果）。
- recommended_top_k：推荐列表，每项 rank(int≥1)、formation_code(str)、
  predicted_win_prob(0..1)、可选 wilson_low/wilson_high、actual_winner、played(bool)。
- sim_prediction：模拟预测，predicted_win_prob(0..1)、wins、total、
  seeds、sim_battle（log 列表，形状同引擎 result["log"]）。

内部字段 fingerprint 由 fingerprint_of 计算并随样本落盘，用于去重。指纹只由「内容」
决定：同一个语义的别名写法（actual_winner 写 0 / "我方" / "attacker"、阵型代码带首尾
空格、scene 大小写、defender.bi 与 defense_buff、推荐的 formation_code 空格）会先被
归一成同一份内容，因此 `fingerprint_of(原始样本) == fingerprint_of(normalize_sample(原始样本))`
恒成立，别名写法导入第二次也会判为重复。

落盘口径
--------
每个样本一个文件：<root>/samples/<fingerprint>.json（原子写：先写 .json.tmp，
os.fsync 后 os.replace）。同内容重复导入时 created=False，不覆盖已有文件。

指标口径
--------
- 预测胜方：p > 0.5 → 0（我方胜）；p < 0.5 → 1（敌方胜）；p == 0.5 → None
  （平局，计入已评估分母但不计判对，返回体给 ties）。
- accuracy = correct / evaluated。
- brier_score = mean((p - y)**2)，y = 1.0 if actual_winner == 0 else 0.0；平局样本照样参与。
- Top-3 命中率：在「recommended_top_k 里 rank <= 3 且至少一条带实战胜负
  （条目级 actual_winner 为 0/1）」的对局里，Top-3 内有任意一套 actual_winner == 0
  的比例；没有这类样本时为 None。played=True 但没写胜负的条目无法判定，不计入。
- Wilson 95% 区间（z = 1.96）对 accuracy 给出 wilson_low/wilson_high。

口径门禁（硬要求）
------------------
默认 min_samples = 20、min_accuracy = 0.85（可覆盖，比较用 >=）：

- evaluated < min_samples（或 evaluated == 0）→ gate_status = "insufficient_samples"；
- 否则 accuracy < min_accuracy → "uncalibrated"；
- 否则 → "calibrated"。

不通过时 wilson_reference_only = True，caveat 必含子串
"模拟参考，不承诺真实胜率"；通过时 wilson_reference_only = False。
"""
import datetime
import hashlib
import json
import math
import os
import pathlib
import re

SCHEMA_VERSION = 1
SCENES = ("arena", "rank", "legend")
SCENE_NAMES = {"arena": "经典竞技场", "rank": "排位赛", "legend": "传奇竞技场"}
SCENE_TO_PVP = {"arena": "经典竞技场", "rank": "排位赛", "legend": "传奇竞技场"}

WINNER_ATTACKER = 0                              # 0 = 我方胜
WINNER_DEFENDER = 1                              # 1 = 敌方胜
WINNER_TEXT = {0: "我方胜", 1: "敌方胜"}
DRAW_PROB = 0.5                                  # p 正好等于它按平局处理
DRAW_EPSILON = 0.0                               # 平局判定容差；0 表示精确等于 0.5
WILSON_Z = 1.96
GATE_MIN_SAMPLES = 20
GATE_MIN_ACCURACY = 0.85
GATE_CAVEAT = "模拟参考，不承诺真实胜率"
GATE_OK_TEXT = "已通过当前校准门禁"
GATE_STATUSES = ("calibrated", "uncalibrated", "insufficient_samples")
PENDING_STATUSES = ("待验证",)                     # plugins.STATUSES 里「未验证」的那一档
HERO_SKILL_RANGE = (300000, 399999)              # 英雄技编号段（30xxxx）
ELEMENT_SKILL_RANGE = (500000, 599999)           # 元能技（元素技）/赋能技编号段（50xxxx）
FINGERPRINT_LENGTH = 24
# 参与指纹的只有「样本内容」：显式 sample_id、导入时间、自由文本 tags/notes、内部
# fingerprint 与 schema_version 都不参与（与模块文档「tags 与 notes 两者都不参与指纹」一致）。
FINGERPRINT_IGNORED = ("sample_id", "recorded_at", "notes", "tags", "fingerprint", "schema_version")
# 单位/记录里表示种族号（raceId）的键：对手原始记录（cl[]、cf.ps[]）用 "r"。
RACE_KEYS = ("race_id", "raceId", "race", "r")
# 阵型/原始记录里表示英雄技（30xxxx）与元能技（元素技，50xxxx）的键。
HERO_SKILL_KEYS = ("hs", "hero", "heroes", "hero_skill", "hero_skill_id")
ELEMENT_SKILL_KEYS = ("tsd", "ts", "element_skill", "element_skill_id", "self_element_skills")
DEFENDER_BUFF_MAX = 9999
TOP_K_HIT_RANK = 3
DEFAULT_STORE_DIR = os.path.join("data", "pvp_calibration")
SAMPLE_FILE_SUFFIX = ".json"
_ISO_FALLBACKS = ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
                  "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%d")


class CalibrationError(ValueError):
    """样本不合法（errors 是 validate_sample 的结构化错误列表）。"""

    def __init__(self, message, errors=None):
        ValueError.__init__(self, message)
        self.errors = list(errors or [])


class EngineUnavailable(RuntimeError):
    """实时引擎路径不可用（缺阵容、缺背包、缺官方资源或引擎报错）。"""


# ---------------------------------------------------------------- 小工具
def _now_iso():
    """当前本地时间（带时区的 ISO 字符串）。"""
    return datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()


def _is_int(value):
    """真整数（排除 bool）。"""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    """有限数值（排除 bool、NaN、inf）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return value == value and abs(value) != float("inf")


def _as_int(value):
    """宽松转整数；空串、None、布尔、非数字都返回 None（不把缺失当 0）。"""
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None


def _error(field, message, code="value"):
    """一条结构化错误。"""
    return {"field": field, "message": message, "code": code}


def _winner_accepts():
    """normalize_winner 接受的等价写法（文档与报错文案共用）。"""
    return ("0 / 1（整数或浮点）、\"0\" / \"1\"、\"attacker\" / \"defender\"、"
            "\"我方\" / \"敌方\"、\"攻方\" / \"守方\"、\"攻击方\" / \"防守方\"")


def normalize_winner(value):
    """实战胜负 → 0（我方胜）/ 1（敌方胜）；不接受的值抛 ValueError。

    接受的等价写法（大小写、首尾空白不敏感）：

    - 整数（或值为整数的浮点）0 / 1；
    - 字符串 "0" / "1"；
    - "attacker" → 0、"defender" → 1；
    - "我方" / "攻方" / "攻击方" → 0；"敌方" / "守方" / "防守方" → 1。

    布尔值、其他整数（2、-1）、其他字符串（"x"）一律报错——绝不把两种
    语义不同的写法悄悄归一。
    """
    if isinstance(value, bool):
        raise ValueError("actual_winner 不能是布尔值：%r；接受 %s" % (value, _winner_accepts()))
    if isinstance(value, int):
        if value in (WINNER_ATTACKER, WINNER_DEFENDER):
            return value
        raise ValueError("actual_winner 只能是 0（我方胜）或 1（敌方胜）：%r" % (value,))
    if isinstance(value, float):
        if value == int(value) and int(value) in (WINNER_ATTACKER, WINNER_DEFENDER):
            return int(value)
        raise ValueError("actual_winner 只能是 0（我方胜）或 1（敌方胜）：%r" % (value,))
    if isinstance(value, str):
        text = value.strip().lower()
        aliases = {"0": 0, "1": 1,
                   "attacker": 0, "defender": 1,
                   "我方": 0, "攻方": 0, "攻击方": 0,
                   "敌方": 1, "守方": 1, "防守方": 1}
        if text in aliases:
            return aliases[text]
        raise ValueError("actual_winner 无法识别：%r；接受 %s" % (value, _winner_accepts()))
    raise ValueError("actual_winner 只能是 0（我方胜）或 1（敌方胜）：%r" % (value,))


def _parse_iso(text):
    """ISO 时间字符串 → datetime；解析失败抛 ValueError。"""
    raw = text.strip()
    candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    if "." in candidate:
        head, _sep, tail = candidate.partition(".")
        digits = "".join(ch for ch in tail if ch.isdigit())
        candidate = head + "." + (digits + "000000")[:6]
        if candidate.endswith("+0000"):
            candidate = candidate[:-5] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(candidate)
    except ValueError:
        pass
    for template in _ISO_FALLBACKS:
        try:
            return datetime.datetime.strptime(raw, template)
        except ValueError:
            continue
    raise ValueError("recorded_at 不是可解析的 ISO 时间：%r（例：2026-11-24T23:55:53+08:00）" % (text,))


def normalize_scene(value):
    """场景归一：字符串去首尾空白并转小写（"RANK " → "rank"）；其他值原样返回交给校验报错。

    归一函数只有这一份：`validate_sample`、`normalize_sample` 与 `canonical_payload`
    都调它，保证「原始样本」「落盘样本」与「指纹内容」用的是同一个 scene。
    """
    return value.strip().lower() if isinstance(value, str) else value


# ---------------------------------------------------------------- defender 归一
def _defender_copy(defender):
    """defender 的浅副本，bi 归一到 defense_buff；冲突时抛 ValueError。"""
    if not isinstance(defender, dict):
        return defender
    out = dict(defender)
    if "bi" in out:
        raw_bi = out.pop("bi")
        if "defense_buff" in out and out["defense_buff"] != raw_bi:
            raise ValueError("defender.bi=%r 与 defender.defense_buff=%r 同时给出且不一致"
                             % (raw_bi, out["defense_buff"]))
        out["defense_buff"] = raw_bi
    return out


def _normalize_defender_aliases(payload):
    """顶层 bi 归一到 defender.defense_buff；返回新 dict（不改入参）。"""
    out = dict(payload)
    top_bi = out.pop("bi", None) if "bi" in out else None
    defender = out.get("defender")
    if isinstance(defender, dict):
        defender = _defender_copy(defender)
        if top_bi is not None:
            if "defense_buff" in defender and defender["defense_buff"] != top_bi:
                raise ValueError("样本顶层 bi=%r 与 defender.defense_buff=%r 同时给出且不一致"
                                 % (top_bi, defender["defense_buff"]))
            defender["defense_buff"] = top_bi
        out["defender"] = defender
    elif top_bi is not None:
        raise ValueError("样本顶层 bi=%r 需要 defender 是对象才能归一" % (top_bi,))
    return out


def _defense_buff_error(value):
    """防御之力的取值检查；合法返回 None，否则返回中文原因。"""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return "defense_buff（防御之力 bi）必须是整数或 null：%r" % (value,)
    if value < 1 or value > DEFENDER_BUFF_MAX:
        return "defense_buff（防御之力 bi）应在 1~%d 之间：%r" % (DEFENDER_BUFF_MAX, value)
    return None


# ---------------------------------------------------------------- Schema 校验
def _validate_common_fields(sample, errors):
    """可选字段的基本类型校验。"""
    if "sample_id" in sample and sample["sample_id"] is not None:
        value = sample["sample_id"]
        if not (isinstance(value, str) and value.strip()):
            errors.append(_error("sample_id", "sample_id 应为非空字符串：%r" % (value,), "type"))
    if "recorded_at" in sample and sample["recorded_at"] is not None:
        value = sample["recorded_at"]
        if not isinstance(value, str):
            errors.append(_error("recorded_at", "recorded_at 应为 ISO 时间字符串：%r" % (value,), "type"))
        else:
            try:
                _parse_iso(value)
            except ValueError as e:
                errors.append(_error("recorded_at", str(e), "format"))
    if "tags" in sample and sample["tags"] is not None:
        value = sample["tags"]
        if not isinstance(value, list) or not all(isinstance(tag, str) and tag for tag in value):
            errors.append(_error("tags", "tags 应为非空字符串的列表：%r" % (value,), "type"))
    if "notes" in sample and sample["notes"] is not None and not isinstance(sample["notes"], str):
        errors.append(_error("notes", "notes 应为字符串：%r" % (sample["notes"],), "type"))


def _formation_decoder():
    """aoqi_client.formation_code.decode；import 失败返回 None。"""
    try:
        from aoqi_client.formation_code import decode
    except Exception:
        return None
    return decode


def _validate_formation_code(sample, errors):
    """阵型代码：必填、首尾格式、能 import 时真实解码。"""
    field = "attacker_formation_code"
    if field not in sample:
        errors.append(_error(field, "缺少必填字段 %s（AQ…LEGEND 格式的我方阵型代码）" % field, "missing"))
        return
    code = sample[field]
    if not isinstance(code, str) or not code.strip():
        errors.append(_error(field, "应为非空字符串：%r" % (code,), "type"))
        return
    code = code.strip()
    if not code.startswith("AQ") or not code.endswith("LEGEND"):
        errors.append(_error(field, "阵型代码应以 AQ 开头、LEGEND 结尾：%r"
                             % (code[:16] + "…" if len(code) > 16 else code,), "format"))
        return
    decode = _formation_decoder()
    if decode is None:
        return                                   # 无法 import 解码器时只查首尾格式（模块文档已写明）
    try:
        decode(code)
    except Exception as e:                       # FormationCodeError 及解码器内部异常都算格式错误
        errors.append(_error(field, "阵型代码无法解码：%s" % e, "format"))


def _validate_topk(sample, errors):
    """recommended_top_k 的逐项校验。"""
    if "recommended_top_k" not in sample or sample["recommended_top_k"] is None:
        return
    value = sample["recommended_top_k"]
    if not isinstance(value, list):
        errors.append(_error("recommended_top_k", "recommended_top_k 应为列表：%r" % (value,), "type"))
        return
    for index, item in enumerate(value):
        field = "recommended_top_k[%d]" % index
        if not isinstance(item, dict):
            errors.append(_error(field, "每项应为对象：%r" % (item,), "type"))
            continue
        rank = item.get("rank")
        if not _is_int(rank) or rank < 1:
            errors.append(_error(field + ".rank", "rank 应为 ≥1 的整数：%r" % (rank,), "value"))
        code = item.get("formation_code")
        if not isinstance(code, str) or not code.strip():
            errors.append(_error(field + ".formation_code", "formation_code 应为非空字符串：%r" % (code,), "type"))
        elif not (code.strip().startswith("AQ") and code.strip().endswith("LEGEND")):
            errors.append(_error(field + ".formation_code", "阵型代码应以 AQ 开头、LEGEND 结尾", "format"))
        prob = item.get("predicted_win_prob")
        if not _is_number(prob) or not 0.0 <= float(prob) <= 1.0:
            errors.append(_error(field + ".predicted_win_prob",
                                 "predicted_win_prob 应为 0~1 的数值：%r" % (prob,), "range"))
        low = item.get("wilson_low")
        high = item.get("wilson_high")
        for name, number in (("wilson_low", low), ("wilson_high", high)):
            if number is None:
                continue
            if not _is_number(number) or not 0.0 <= float(number) <= 1.0:
                errors.append(_error(field + "." + name, "%s 应为 0~1 的数值：%r" % (name, number), "range"))
        if _is_number(low) and _is_number(high) and float(low) > float(high):
            errors.append(_error(field + ".wilson_low", "wilson_low 不能大于 wilson_high：%r > %r"
                                 % (low, high), "value"))
        if "actual_winner" in item and item["actual_winner"] is not None:
            try:
                normalize_winner(item["actual_winner"])
            except ValueError as e:
                errors.append(_error(field + ".actual_winner", str(e), "value"))
        if "played" in item and item["played"] is not None and not isinstance(item["played"], bool):
            errors.append(_error(field + ".played", "played 应为布尔值：%r" % (item["played"],), "type"))


def _validate_sim_prediction(sample, errors):
    """sim_prediction 的字段校验。"""
    if "sim_prediction" not in sample or sample["sim_prediction"] is None:
        return
    value = sample["sim_prediction"]
    if not isinstance(value, dict):
        errors.append(_error("sim_prediction", "sim_prediction 应为对象：%r" % (value,), "type"))
        return
    prob = value.get("predicted_win_prob")
    if prob is not None and (not _is_number(prob) or not 0.0 <= float(prob) <= 1.0):
        errors.append(_error("sim_prediction.predicted_win_prob",
                             "predicted_win_prob 应为 0~1 的数值：%r" % (prob,), "range"))
    for name in ("wins", "total"):
        number = value.get(name)
        if number is None:
            continue
        if not _is_int(number) or number < 0:
            errors.append(_error("sim_prediction." + name, "%s 应为 ≥0 的整数：%r" % (name, number), "range"))
    wins, total = value.get("wins"), value.get("total")
    if _is_int(wins) and _is_int(total) and wins > total:
        errors.append(_error("sim_prediction.wins", "wins 不能大于 total：%r > %r" % (wins, total), "value"))
    seeds = value.get("seeds")
    if seeds is not None and not isinstance(seeds, (list, int)):
        errors.append(_error("sim_prediction.seeds", "seeds 应为整数或整数列表：%r" % (seeds,), "type"))
    if isinstance(seeds, list) and not all(_is_int(seed) for seed in seeds):
        errors.append(_error("sim_prediction.seeds", "seeds 列表里应全是整数：%r" % (seeds,), "type"))
    sim_battle = value.get("sim_battle")
    if sim_battle is not None and not isinstance(sim_battle, (dict, list)):
        errors.append(_error("sim_prediction.sim_battle", "sim_battle 应为对象或列表：%r" % (sim_battle,), "type"))


def validate_sample(sample):
    """校验一条样本，返回结构化错误列表（空列表 = 合法）。

    每项至少 field / message / code；field 用点号路径（如 recommended_top_k[0].rank）。
    校验前会先做 bi → defense_buff 的归一，所以「只写 bi」的样本与
    「只写 defense_buff」的样本校验结果一致。
    """
    if not isinstance(sample, dict):
        return [_error("", "样本必须是对象（dict）：%r" % (sample,), "type")]
    errors = []
    try:
        payload = _normalize_defender_aliases(sample)
    except ValueError as e:
        errors.append(_error("defender.defense_buff", str(e), "value"))
        payload = dict(sample)
    scene = payload.get("scene")
    if "scene" not in payload:
        errors.append(_error("scene", "缺少必填字段 scene（%s 之一）" % "、".join(SCENES), "missing"))
    elif normalize_scene(scene) not in SCENES:
        errors.append(_error("scene", "scene 只能是 %s 之一（大小写与首尾空白不敏感）：%r"
                             % ("、".join(SCENES), scene), "value"))
    _validate_formation_code(payload, errors)
    if "actual_winner" not in payload:
        errors.append(_error("actual_winner", "缺少必填字段 actual_winner（0=我方胜 / 1=敌方胜）", "missing"))
    else:
        try:
            normalize_winner(payload["actual_winner"])
        except ValueError as e:
            errors.append(_error("actual_winner", str(e), "value"))
    if "defender" not in payload:
        errors.append(_error("defender", "缺少必填字段 defender（对手守阵信息）", "missing"))
    else:
        defender = payload["defender"]
        if not isinstance(defender, dict):
            errors.append(_error("defender", "defender 应为对象：%r" % (defender,), "type"))
        else:
            reason = _defense_buff_error(defender.get("defense_buff"))
            if reason:
                errors.append(_error("defender.defense_buff", reason, "value"))
    for name in ("attacker_lineup", "real_battle"):
        value = payload.get(name)
        if value is not None and not isinstance(value, dict):
            errors.append(_error(name, "%s 应为对象：%r" % (name, value), "type"))
    for name in ("attacker_roster_path", "real_battle_path"):
        value = payload.get(name)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            errors.append(_error(name, "%s 应为非空字符串：%r" % (name, value), "type"))
    _validate_topk(payload, errors)
    _validate_sim_prediction(payload, errors)
    _validate_common_fields(payload, errors)
    return errors


def ensure_valid(sample):
    """校验并返回归一化副本；不合法时抛 CalibrationError（errors 带明细）。"""
    errors = validate_sample(sample)
    if errors:
        raise CalibrationError(_error_text(errors), errors)
    return normalize_sample(sample)


def _error_text(errors):
    """结构化错误 → 一句中文（报错与命令行共用）。"""
    text = "；".join("%s：%s" % (item["field"] or "样本", item["message"]) for item in errors)
    return "样本不合法（%d 处）：%s" % (len(errors), text)


# ---------------------------------------------------------------- 指纹与归一化
def _canonical_winner(value):
    """指纹里的实战胜负：能归一就归一成 0/1，非法值原样保留（由 validate_sample 报错）。"""
    if value is None:
        return None
    try:
        return normalize_winner(value)
    except (TypeError, ValueError):
        return value


def canonical_payload(sample):
    """参与指纹的内容：只保留样本内容，并把「同一个意思的不同写法」规范成同一份。

    忽略 key 见 FINGERPRINT_IGNORED（sample_id / recorded_at / notes / tags / fingerprint /
    schema_version）。规范化的字段（都是同一个语义的别名/等价写法）：

    - scene：走 normalize_scene（大小写、首尾空白）；
    - actual_winner：走 normalize_winner（"我方" / "attacker" / 0 → 0）；
    - attacker_formation_code 与 recommended_top_k[].formation_code：去掉首尾空白；
    - recommended_top_k[].actual_winner：同样走 normalize_winner；
    - defender 的 bi / defense_buff：走 _normalize_defender_aliases（bi 归一到 defense_buff）。

    因此 `fingerprint_of(原始样本) == fingerprint_of(normalize_sample(原始样本))` 恒成立，
    「先用别名写法导入、再用规范写法导入」会被判为同一条。
    """
    payload = {}
    for key, value in (sample or {}).items():
        if key in FINGERPRINT_IGNORED:
            continue
        payload[key] = value
    try:
        payload = _normalize_defender_aliases(payload)
    except ValueError:
        payload = dict(payload)
    payload["schema_version"] = int(payload.get("schema_version") or SCHEMA_VERSION)
    if "scene" in payload:
        payload["scene"] = normalize_scene(payload["scene"])
    code = payload.get("attacker_formation_code")
    if isinstance(code, str):
        payload["attacker_formation_code"] = code.strip()
    if "actual_winner" in payload:
        payload["actual_winner"] = _canonical_winner(payload["actual_winner"])
    topk = payload.get("recommended_top_k")
    if isinstance(topk, list):
        rows = []
        for item in topk:
            if not isinstance(item, dict):
                rows.append(item)
                continue
            row = dict(item)
            if isinstance(row.get("formation_code"), str):
                row["formation_code"] = row["formation_code"].strip()
            if "actual_winner" in row:
                row["actual_winner"] = _canonical_winner(row.get("actual_winner"))
            rows.append(row)
        payload["recommended_top_k"] = rows
    return payload


def fingerprint_of(sample):
    """样本内容指纹：规范化 JSON（sort_keys=True）的 sha256 前 24 位。

    sample_id、recorded_at、tags、notes 与内部 fingerprint 不参与，所以「显式 sample_id」
    与「自动 sample_id」、或只有标签/备注不同的同一条对局，都是同一个指纹（用于去重）。
    对原始样本与 `normalize_sample()` 的结果算出的指纹严格相同（见 canonical_payload）。
    """
    text = json.dumps(canonical_payload(sample), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:FINGERPRINT_LENGTH]


def normalize_sample(sample):
    """返回归一化副本（不修改入参）；不合法时抛 CalibrationError。"""
    errors = validate_sample(sample)
    if errors:
        raise CalibrationError(_error_text(errors), errors)
    payload = _normalize_defender_aliases(dict(sample))
    out = dict(payload)
    out["schema_version"] = SCHEMA_VERSION
    out["recorded_at"] = payload.get("recorded_at") or _now_iso()
    out["tags"] = list(payload.get("tags") or [])
    out["notes"] = payload.get("notes") or ""
    out["scene"] = normalize_scene(payload["scene"])
    out["actual_winner"] = normalize_winner(payload["actual_winner"])
    if isinstance(payload.get("attacker_formation_code"), str):
        out["attacker_formation_code"] = payload["attacker_formation_code"].strip()
    if "recommended_top_k" in out and out["recommended_top_k"] is not None:
        rows = []
        for item in out["recommended_top_k"]:
            row = dict(item)
            if row.get("actual_winner") is not None:
                row["actual_winner"] = normalize_winner(row["actual_winner"])
            if isinstance(row.get("formation_code"), str):
                row["formation_code"] = row["formation_code"].strip()
            rows.append(row)
        out["recommended_top_k"] = rows
    # 指纹必须在**全部规范化之后**算：canonical_payload 对同一语义的别名写法（"我方"/0、
    # 首尾空格的阵型代码、bi/defense_buff）产出同一份内容，所以
    # fingerprint_of(原始样本) == fingerprint_of(这里返回的样本) == out["fingerprint"]。
    fingerprint = fingerprint_of(out)
    out["fingerprint"] = fingerprint
    out["sample_id"] = (str(payload["sample_id"]).strip()
                        if payload.get("sample_id") else "pvp-" + fingerprint)
    return out


# ---------------------------------------------------------------- 存储
def _atomic_write_text(path, text):
    """原子写：同目录 .tmp → os.fsync → os.replace。"""
    path = pathlib.Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(str(tmp), "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
        stream.flush()
        try:
            os.fsync(stream.fileno())
        except OSError:
            pass
    os.replace(str(tmp), str(path))


class CalibrationStore(object):
    """校准集存储：每个样本一个 <root>/samples/<fingerprint>.json。

    - 目录惰性创建（只有 add 写入时才建），import 与 load_all 都不建目录；
    - 写入原子（.tmp + os.replace）；
    - 同指纹重复导入返回 created=False，不覆盖已有文件；
    - 读不出来的文件记进 self.warnings 并跳过（不崩）。
    """

    def __init__(self, root_dir=DEFAULT_STORE_DIR):
        self.root = pathlib.Path(root_dir)
        self.warnings = []

    @property
    def samples_dir(self):
        return self.root / "samples"

    def path_of(self, fingerprint):
        """该指纹对应的样本文件路径。"""
        return self.samples_dir / (fingerprint + SAMPLE_FILE_SUFFIX)

    def add(self, sample):
        """导入一条样本 → {"sample_id", "fingerprint", "created", "path"}。

        非法样本抛 CalibrationError；已存在同指纹样本时 created=False。
        """
        normalized = ensure_valid(sample)
        fingerprint = normalized["fingerprint"]
        path = self.path_of(fingerprint)
        if path.exists():
            existing = self._read_sample(path)
            sample_id = (existing or {}).get("sample_id") or normalized["sample_id"]
            return {"sample_id": sample_id, "fingerprint": fingerprint, "created": False, "path": str(path)}
        self.samples_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(path, json.dumps(normalized, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        return {"sample_id": normalized["sample_id"], "fingerprint": fingerprint, "created": True,
                "path": str(path)}

    def _read_sample(self, path):
        """读一个样本文件；失败时记警告返回 None。"""
        try:
            with open(str(path), encoding="utf-8-sig") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as e:
            self.warnings.append("%s 读取失败：%s" % (path, e))
            return None
        if not isinstance(data, dict):
            self.warnings.append("%s 不是对象样本，已跳过" % path)
            return None
        if not data.get("fingerprint"):
            try:
                data["fingerprint"] = fingerprint_of(data)
            except (TypeError, ValueError) as e:
                self.warnings.append("%s 指纹计算失败：%s" % (path, e))
        return data

    def load_all(self):
        """读回全部样本（按指纹排序）；目录不存在时返回空列表且不创建目录。"""
        if not self.samples_dir.is_dir():
            return []
        samples = []
        try:
            names = sorted(os.listdir(str(self.samples_dir)))
        except OSError as e:
            self.warnings.append("%s 目录读取失败：%s" % (self.samples_dir, e))
            return []
        for name in names:
            if not name.endswith(SAMPLE_FILE_SUFFIX):
                continue
            data = self._read_sample(self.samples_dir / name)
            if data is not None:
                samples.append(data)
        samples.sort(key=lambda item: str(item.get("fingerprint") or ""))
        return samples

    def filter(self, scene=None, tags=None):
        """按场景与标签过滤（tags 要求全部包含；可传单个字符串或列表）。"""
        wanted = []
        if isinstance(tags, str):
            wanted = [tags]
        elif isinstance(tags, (list, tuple)):
            wanted = [tag for tag in tags if isinstance(tag, str)]
        result = []
        for sample in self.load_all():
            if scene is not None and sample.get("scene") != scene:
                continue
            sample_tags = sample.get("tags") or []
            if wanted and not all(tag in sample_tags for tag in wanted):
                continue
            result.append(sample)
        return result

    def summary(self):
        """统计摘要：总数、分场景分布、带战报数、带 Top-K 数、带模拟预测数。"""
        samples = self.load_all()
        by_scene = {scene: 0 for scene in SCENES}
        with_real_battle = 0
        with_top_k = 0
        with_sim_prediction = 0
        tags = {}
        for sample in samples:
            scene = sample.get("scene")
            if scene in by_scene:
                by_scene[scene] += 1
            if sample.get("real_battle_path") or sample.get("real_battle"):
                with_real_battle += 1
            if sample.get("recommended_top_k"):
                with_top_k += 1
            if sample.get("sim_prediction"):
                with_sim_prediction += 1
            for tag in sample.get("tags") or []:
                tags[tag] = tags.get(tag, 0) + 1
        return {"root": str(self.root), "total": len(samples), "by_scene": by_scene,
                "with_real_battle": with_real_battle, "with_top_k": with_top_k,
                "with_sim_prediction": with_sim_prediction, "tags": tags,
                "warnings": list(self.warnings)}


# ---------------------------------------------------------------- 指标
def predicted_winner(prob):
    """预测胜方：p > 0.5 → 0；p < 0.5 → 1；p == 0.5（容差内）→ None（平局）。"""
    if not _is_number(prob):
        raise ValueError("预测概率应为 0~1 的数值：%r" % (prob,))
    number = float(prob)
    if not 0.0 <= number <= 1.0:
        raise ValueError("预测概率应在 0~1 之间：%r" % (prob,))
    if abs(number - DRAW_PROB) <= DRAW_EPSILON:
        return None
    return WINNER_ATTACKER if number > DRAW_PROB else WINNER_DEFENDER


def wilson_interval(successes, total, z=WILSON_Z):
    """标准 Wilson score interval（95% 用 z=1.96）→ (low, high)；total == 0 时 (None, None)。"""
    if not _is_int(total) or total <= 0:
        return None, None
    count = max(0, min(int(successes), int(total)))
    p = count / float(total)
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = z * math.sqrt(p * (1.0 - p) / total + z2 / (4.0 * total * total)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def _accuracy_block(pairs):
    """[(prob, actual), …] → evaluated / correct / ties / accuracy。"""
    evaluated = len(pairs)
    correct = 0
    ties = 0
    for prob, actual in pairs:
        winner = predicted_winner(prob)
        if winner is None:
            ties += 1
        elif winner == actual:
            correct += 1
    accuracy = (correct / float(evaluated)) if evaluated else None
    return {"evaluated": evaluated, "correct": correct, "ties": ties, "accuracy": accuracy}


def brier_score(pairs):
    """Brier 分数 = mean((p - y)^2)，y = 1.0 表示我方胜；没有样本时 None。"""
    if not pairs:
        return None
    total = 0.0
    for prob, actual in pairs:
        target = 1.0 if actual == WINNER_ATTACKER else 0.0
        total += (float(prob) - target) ** 2
    return total / len(pairs)


def _top3_block(samples):
    """Top-3 推荐命中率。

    参与 = recommended_top_k 里 rank <= 3 且带条目级 actual_winner（0/1）的对局；
    命中 = 参与对局的 Top-3 条目里至少一条 actual_winner == 0（我方胜）。
    """
    evaluated = 0
    hits = 0
    for sample in samples:
        top = sample.get("recommended_top_k") or []
        feedback = []
        for item in top:
            if not isinstance(item, dict):
                continue
            rank = item.get("rank")
            if not _is_int(rank) or rank > TOP_K_HIT_RANK:
                continue
            if item.get("actual_winner") is None:
                continue
            try:
                feedback.append(normalize_winner(item["actual_winner"]))
            except ValueError:
                continue
        if not feedback:
            continue
        evaluated += 1
        if WINNER_ATTACKER in feedback:
            hits += 1
    rate = (hits / float(evaluated)) if evaluated else None
    return {"top3_hits": hits, "top3_evaluated": evaluated, "top3_hit_rate": rate}


#: 校准分桶的边界（2026-12-09）：0-30 / 30-50 / 50-70 / 70-90 / 90-100%。
#:
#: 为什么按这五档：3 种子时胜率只有 0/0.333/0.667/1.0 四个值，「70–90%」桶恒为空，
#: 校准报告看不出「高置信桶系统性乐观」这个最关键的现象。10 种子后每档都有样本，
#: 加权 ECE 才有意义（它按桶内样本数加权，不夸大稀疏桶的影响）。
CALIBRATION_BUCKETS = ((0.0, 0.30, "0-30%"), (0.30, 0.50, "30-50%"),
                        (0.50, 0.70, "50-70%"), (0.70, 0.90, "70-90%"),
                        (0.90, 1.000001, "90-100%"))


def calibration_buckets(pairs):
    """`[(prob, actual), …]` → 分桶统计 + 加权 ECE（Expected Calibration Error）。

    每桶给：`count` / `mean_prob`（平均预测）/ `actual_rate`（实际攻方胜率）/
    `gap`（实际 − 预测，正数=偏悲观、负数=偏乐观）/ `abs_gap`（加权用）。
    ECE = Σ (n_i / N) × |actual_rate_i − mean_prob_i|（桶按左闭右开，1.0 归最后一桶）。
    没有样本时各桶 count=0、`ece=None`（**不拿 0 冒充「完美校准」**）。
    """
    rows = []
    total = len(pairs or ())
    weighted = 0.0
    for low, high, label in CALIBRATION_BUCKETS:
        bucket = [(float(prob), int(actual)) for prob, actual in pairs or ()
                  if low <= float(prob) < high]
        count = len(bucket)
        if count:
            mean_prob = sum(prob for prob, _actual in bucket) / float(count)
            actual_rate = (sum(1 for _prob, actual in bucket
                            if actual == WINNER_ATTACKER) / float(count))
            gap = actual_rate - mean_prob
            weighted += (float(count) / float(total)) * abs(gap)
        else:
            mean_prob = None
            actual_rate = None
            gap = None
        rows.append({"label": label, "low": low, "high": high, "count": count,
                     "mean_prob": mean_prob, "actual_rate": actual_rate,
                     "gap": gap, "abs_gap": (abs(gap) if gap is not None else None)})
    return {"buckets": rows, "ece": (weighted if total else None), "total": total}


def _gate(evaluated, accuracy, min_samples, min_accuracy):
    """口径门禁状态机 → (gate_status, wilson_reference_only, caveat)。"""
    if evaluated < min_samples or evaluated == 0:
        status = "insufficient_samples"
        reason = "样本不足：已评估 %d 场 < 门槛 %d 场" % (evaluated, min_samples)
    elif accuracy is None or accuracy < min_accuracy:
        status = "uncalibrated"
        shown = "无法计算" if accuracy is None else "%.2f%%" % (accuracy * 100)
        reason = "判对率 %s < 门槛 %.2f%%" % (shown, min_accuracy * 100)
    else:
        return ("calibrated", False,
                "%s：已评估 %d 场、判对率 %.2f%% ≥ %.2f%%（样本下限 %d 场）；结论仍应随真实战报持续更新"
                % (GATE_OK_TEXT, evaluated, accuracy * 100, min_accuracy * 100, min_samples))
    caveat = "%s（%s）；Wilson 区间只作参考，不代表真实胜率区间" % (GATE_CAVEAT, reason)
    return status, True, caveat


# ---------------------------------------------------------------- 预测值收集
def _probability_of(value):
    """预测值归一：数字 → (float, extra)；对象取 predicted_win_prob/prob/p_win0。"""
    if _is_number(value):
        prob = float(value)
        if not 0.0 <= prob <= 1.0:
            raise ValueError("预测概率应在 0~1 之间：%r" % (value,))
        return prob, {}
    if isinstance(value, dict):
        for key in ("predicted_win_prob", "prob", "p_win0", "p"):
            if key in value and value[key] is not None:
                prob, _extra = _probability_of(value[key])
                extra = {name: value.get(name) for name in ("wins", "total", "seeds", "sim_battle",
                                                          "input_check", "warnings")
                         if value.get(name) is not None}
                return prob, extra
        raise ValueError("预测对象里没有 predicted_win_prob：%r" % (sorted(value),))
    raise ValueError("预测值应为 0~1 的数值或含 predicted_win_prob 的对象：%r" % (value,))


def _sample_prediction(sample):
    """样本自带的 sim_prediction.predicted_win_prob → (prob, extra) 或 (None, {})。"""
    data = sample.get("sim_prediction")
    if not isinstance(data, dict) or data.get("predicted_win_prob") is None:
        return None, {}
    try:
        return _probability_of(data["predicted_win_prob"])
    except ValueError:
        return None, {}


def collect_predictions(samples, predictor=None, run_sim=False, engine_runner=None, seeds=(0, 1, 2),
                        src=None, plugins=None, presets=None):
    """收集每个样本的预测概率 → (rows, skipped, warnings, engine_info)。

    优先级：predictor > 实时引擎（engine_runner，或 run_sim 且给了 src+plugins）
    > 样本自带 sim_prediction。都没有时计入 skipped。
    """
    seed_list = [int(seed) for seed in (seeds or ()) if _is_int(seed)] or [0]
    warnings = []
    runner = engine_runner
    if runner is None and run_sim:
        if src is not None and plugins is not None:
            runner = make_engine_runner(src, plugins, presets=presets)
        else:
            warnings.append("实时引擎路径不可用：没有传入官方资源（src）与插件库（plugins），"
                            "本次只评估已有预测值")
    rows = []
    skipped = []
    engine_info = {"attempted": 0, "succeeded": 0, "failed": 0}
    for index, sample in enumerate(samples or []):
        if not isinstance(sample, dict):
            skipped.append({"sample_id": "样本%d" % (index + 1), "reason": "样本不是对象"})
            continue
        sample_id = sample.get("sample_id") or "样本%d" % (index + 1)
        try:
            actual = normalize_winner(sample.get("actual_winner"))
        except ValueError as e:
            skipped.append({"sample_id": sample_id, "reason": "actual_winner 不合法：%s" % e})
            continue
        prob = None
        origin = None
        extra = {}
        if predictor is not None:
            try:
                prob, extra = _probability_of(predictor(sample))
                origin = "predictor"
            except Exception as e:                # 自定义预测器出错只跳过这一场
                skipped.append({"sample_id": sample_id, "reason": "predictor 失败：%s：%s"
                                % (type(e).__name__, e)})
                continue
        if prob is None and runner is not None:
            engine_info["attempted"] += 1
            try:
                prob, extra = _probability_of(runner(sample, seed_list))
                origin = "engine"
                engine_info["succeeded"] += 1
            except Exception as e:
                engine_info["failed"] += 1
                reason = "实时引擎失败：%s：%s" % (type(e).__name__, e)
                warnings.append("%s：%s" % (sample_id, reason))
                skipped.append({"sample_id": sample_id, "reason": reason})
                continue
        if prob is None:
            prob, extra = _sample_prediction(sample)
            origin = "sample"
        if prob is None:
            skipped.append({"sample_id": sample_id, "reason": "缺少模拟预测（sim_prediction / predictor / 引擎）"})
            continue
        winner = predicted_winner(prob)
        rows.append({"sample": sample, "sample_id": sample_id, "scene": sample.get("scene"),
                     "prob": prob, "actual": actual, "predicted": winner, "origin": origin,
                     "tie": winner is None, "correct": (winner is not None and winner == actual),
                     "extra": extra})
    return rows, skipped, warnings, engine_info


# ---------------------------------------------------------------- 实时引擎路径（可选）
def _records_with_int_keys(records):
    """守阵精灵记录 → 键能转成整数的都转回 int（JSON 往返会把 int 键变成字符串）。"""
    if isinstance(records, list):
        return records
    out = {}
    for key, value in records.items():
        instance = key
        if isinstance(key, str) and key.strip().lstrip("-").isdigit():
            try:
                instance = int(key)
            except (TypeError, ValueError):
                instance = key
        out[instance] = value
    return out


def defender_message(sample):
    """样本 → pvp_input 可用的对手消息；缺 cf / records 时返回 None。

    `records` 的键在 JSON 里一律是字符串（JSON 对象键只能是字符串），而 `lineup_from_opponent`
    按整数实例号查记录；这里统一把能转成整数的键转回去，否则读回来的样本会
    「6 只精灵缺少记录、右阵装配后没有任何有效单位」——这是真实数据跑 eval 的阻断性兼容 bug。
    """
    defender = (sample or {}).get("defender")
    if not isinstance(defender, dict):
        return None
    message = {}
    for key in ("uid", "name", "cf", "records"):
        if key in defender:
            message[key] = defender[key]
    if not isinstance(message.get("cf"), dict) or not isinstance(message.get("records"), (dict, list)):
        return None
    message["records"] = _records_with_int_keys(message["records"])
    if "defense_buff" in defender:
        message["defense_buff"] = defender["defense_buff"]
    return message


def load_roster(path):
    """读背包 JSON（pets 列表或裸列表）→ roster dict；读不了返回 None。"""
    if not path:
        return None
    try:
        with open(str(path), encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (OSError, ValueError):
        return None
    if isinstance(data, dict):
        return data if isinstance(data.get("pets"), list) else None
    if isinstance(data, list):
        return {"pets": data}
    return None


def make_engine_runner(src, plugins, presets=None, scene_names=None, affix=None):
    """官方资源 + 插件库 → engine_runner(sample, seeds)（惰性 import 引擎与 lineup）。

    `affix`（Phase 2 修复 3）：显式指定攻方阵型加成，仅 `--affix-sensitivity` 的敏感性
    重跑使用；默认 None 时与旧行为逐位相同（仍按战报代码/默认 0 装配）。
    """

    def runner(sample, seeds):
        return engine_predict(sample, src=src, plugins=plugins, presets=presets, seeds=seeds,
                              scene_names=scene_names, affix_override=affix)

    return runner

def _age_days(newer, older):
    """两个 ISO 时间 → 相差天数（newer − older）；任一解析失败返回 None。

    允许一端带时区、一端不带（背包 generated_at 常是本地时间，战报 created_at 带 +08:00）：
    这种混合情形按「同一本地时钟」直接相减，只用于「快照是否过期」的粗告警。
    """
    if not newer or not older:
        return None
    try:
        first, second = _parse_iso(str(newer)), _parse_iso(str(older))
    except (ValueError, TypeError):
        return None
    if (first.tzinfo is None) != (second.tzinfo is None):
        first, second = first.replace(tzinfo=None), second.replace(tzinfo=None)
    try:
        return (first - second).total_seconds() / 86400.0
    except TypeError:
        return None


def opening_hp_from_report(sample, src=None, notes=None, battle=None):
    """样本 → 我方战报真实开战 `max_hp`（R2-SIM-1）；取不到返回 None。

    来源优先级与 `_resolve_real_battle` 一致（内嵌 `real_battle` > `real_battle_path` >
    按 `record_key` 只读回查 `<bench>/battles/<key>/battle-inspection.json`），**严格只读**。
    只收我方（team 0）主精灵、排除 `ias`/`ibs` 伴生，键是 `(本体 raceId, 格子)`。

    `battle` 传入已解析好的战报时不再重复读盘（调用方通常还要拿 `battle["fighters"]`
    做战报 uid 对号，两次读同一份文件纯属浪费）。
    """
    notes = notes if notes is not None else []
    if battle is None:
        battle = _resolve_real_battle(sample, notes)
    if battle is None:
        return None
    from .lineup import report_opening_hp
    base_of = base_of_mapping(src) if src is not None else None
    rows = report_opening_hp(battle, base_of=base_of, team=0)
    return rows or None

def attacker_affix_of(sample):
    """样本攻方阵型加成 → 0–9 的 int；代码里没有合法 a 时 None（**不抛异常**）。

    样本 Schema 里**没有**独立的档位字段（`attacker_formation_code` 是唯一来源），
    所以这里只解阵型代码顶层的 a；解码失败同样返回 None，由调用方按 0 处理。
    与 `lineup.affix_from_code` 同口径（同一个解码器），不放两份解析逻辑。
    """
    code = (sample or {}).get("attacker_formation_code")
    if not isinstance(code, str) or not code.strip():
        return None
    try:
        # 惰性 import：本模块顶部不 import 引擎（模块文档的承诺），只在真正需要时拉一次；
        # 与 `opening_hp_from_report` 里惰性 import `report_opening_hp` 是同一种做法。
        from .lineup import affix_from_code
    except Exception:
        return None
    return affix_from_code(code.strip())


def _affix_source_of(sample):
    """攻方阵型加成来源：`"code"`（代码里真的写了 a）/ `"default"`（缺字段）。

    与 `attacker_affix_of` 的区别：那个返回**值**（缺失时 None，调用方按 0 处理），
    这里返回**来源**，用来把「战报没带 a、被默认成 0」与「玩家真的选了 0 档」区分开。
    解不开代码时返回 `"unknown"`（不猜）。
    """
    code = (sample or {}).get("attacker_formation_code")
    if not isinstance(code, str) or not code.strip():
        return "unknown"
    try:
        from aoqi_client.formation_code import decode
        from aoqi_sim.lineup import affix_from_formation

        decoded = decode(code.strip())
    except Exception:                                   # noqa: BLE001 - 解不开就不判
        return "unknown"
    return "code" if affix_from_formation(decoded) is not None else "default"


def _attacker_psychic_of(sample):
    """样本攻阵码 → `(通灵技 id, 是否推定)`；代码里没有 `sc.p` 时按**推定**标记。

    口径（2026-12-09）：战报反编出来的攻阵码经常缺 `sc.p`（今日 3 场里 2 场缺），
    引擎只能用推定值。这条信息此前只散落在 warnings 里，报告顶部看不到——
    `attacker_psychic_inferred=True` 让「这次校准用的是推定通灵技」一眼可见。
    代码解不开时返回 `(None, False)`（不是「推定」，是「没有依据」，不猜）。
    """
    code = (sample or {}).get("attacker_formation_code")
    if not isinstance(code, str) or not code.strip():
        return None, False
    try:
        from aoqi_client.formation_code import decode

        decoded = decode(code.strip())
    except Exception:                                   # noqa: BLE001 - 解不开就不判
        return None, False
    sc = decoded.get("sc") if isinstance(decoded.get("sc"), dict) else {}
    item = sc.get("p") if isinstance(sc.get("p"), dict) else {}
    skill = _as_int(item.get("i"))
    if skill is None or skill <= 0:
        return None, True
    return skill, False


def _input_check_of(roster, sample, inp, runs, warnings):
    """输入侧自检（SIM-2，只读）：背包快照年龄、未拥有降级装配、全队速度与先手。

    - roster_age_days：roster.json 的 generated_at 比战报 recorded_at 早多少天；> 2 天时
      在 warnings 里追加一条醒目告警（今日 6/7 场命中：11-29 的背包装不出 12-04 的新精灵）。
    - unowned_degraded：from_formation 降级装配的结构化记录（slot/race/base_race/name/reason）。
    - speed：引擎第 1 个大回合判先手时的全队速度与先手方（与 batch.summary.speed 同口径）。
    """
    generated = (roster or {}).get("generated_at") if isinstance(roster, dict) else None
    recorded = (sample or {}).get("recorded_at")
    age = _age_days(recorded, generated)
    if age is not None and age > 2:
        warnings.append("背包快照比战报早 %.1f 天（%s < %s）：快照里没有的精灵按养成模板 5 降级装配，"
                        "面板不是真实养成" % (age, generated, recorded))
    sources = (inp.get("sources") or {}) if isinstance(inp, dict) else {}
    degraded = [item for item in (sources.get("unowned_degraded") or []) if isinstance(item, dict)]
    # R2-SIM-1：战报初值校准明细（有 panel_calibrated 键才出现，旧输入逐字节不变）
    calibrated = [item for item in (sources.get("panel_calibrated") or []) if isinstance(item, dict)]
    speed = None
    for run in runs or ():
        block = (run.get("summary") or {}).get("speed")
        if isinstance(block, dict) and block.get("available"):
            speed = {"first_team": block.get("first_team"),
                     "teams": dict((str(key), {"total": (value or {}).get("total"),
                                               "complete": bool((value or {}).get("complete"))})
                                   for key, value in (block.get("teams") or {}).items())}
            break
    counts = dict((str(team), sum(1 for unit in (inp.get("units") or [])
                                  if isinstance(unit, dict) and unit.get("team") == team))
                  for team in (0, 1)) if isinstance(inp, dict) else {}
    # 攻方阵型加成来源（2026-12-07，D2）：引擎路径不带 left_spec，所以攻方档位只能来自
    # 样本 attacker_formation_code 顶层的 a；这里把它读回来写进自检块，
    # 让「校准/复盘时攻方档位被静默清零」这种问题在报告里一眼可见。
    affix = attacker_affix_of(sample)
    # `affix_source` 必须区分「代码里真的写了 a」与「缺字段被默认成 0」：今日 3 场里 2 场
    # 战报反编的码**根本没有顶层 a**，若统一报 "code" 就会把「缺省」冒充成「用户选择」，
    # 这正是诊断报告 A2 说的「同档位两条链路」矛盾的来源。
    affix_source = _affix_source_of(sample)
    # 攻方通灵技是否靠「推定」（2026-12-09）：战报反编缺 `sc.p` 时引擎只能用推定值，
    # 这就是「同一场对局两条链路用了不同档位」的根源之一，必须显式写在自检块里。
    psychic, psychic_inferred = _attacker_psychic_of(sample)
    return {"roster_generated_at": generated, "recorded_at": recorded,
            "roster_age_days": None if age is None else round(age, 2),
            "roster_stale": bool(age is not None and age > 2),
            "unowned_degraded": degraded, "unit_count": counts, "speed": speed,
            "panel_calibrated": calibrated, "panel_calibrated_count": len(calibrated),
            "attacker_affix": affix,
            "attacker_affix_source": affix_source,
            "attacker_psychic": psychic,
            "attacker_psychic_inferred": bool(psychic_inferred)}

def engine_predict(sample, src, plugins, presets=None, seeds=(0, 1, 2), scene_names=None,
                   affix_override=None):
    """按样本阵容跑批 → {"predicted_win_prob", "wins", "total", "seeds", "sim_battle", "warnings", "input_check"}。

    需要 attacker_formation_code、可读的 attacker_roster_path、defender 里的
    cf + records；任何一项缺失或引擎报错都抛 EngineUnavailable（由调用方降级）。
    装配固定用 `unowned_policy="template"`：背包快照里没有的精灵按官方图鉴 + 养成模板 5 降级
    （bi_44822651087 的 7722）；`input_check` 带背包快照年龄、降级记录、全队速度与先手、
    单位数，供 diagnose 填 roster_age_days / 归一单位对账 / speed_check。
    """
    if not src or not plugins:
        raise EngineUnavailable("缺少官方资源或插件库")
    code = (sample or {}).get("attacker_formation_code")
    if not isinstance(code, str) or not code.strip():
        raise EngineUnavailable("样本没有 attacker_formation_code")
    opponent = defender_message(sample)
    if opponent is None:
        raise EngineUnavailable("样本 defender 缺少 cf（阵型）或 records（守阵精灵记录）")
    roster = load_roster((sample or {}).get("attacker_roster_path"))
    if roster is None:
        raise EngineUnavailable("样本没有可读的 attacker_roster_path（我方背包 JSON）")
    scene_name = (scene_names or SCENE_TO_PVP).get((sample or {}).get("scene"))
    if scene_name is None:
        raise EngineUnavailable("场景 %r 无法映射到 PVP 场景" % ((sample or {}).get("scene"),))
    if _is_int(seeds):                            # 允许直接给单个种子（命令行侧始终是列表）
        seeds = (seeds,)
    seed_list = [int(seed) for seed in (seeds or ()) if _is_int(seed)] or [0]
    # run_batch 只能跑「从 start 开始的连续 count 个种子」。非连续的种子（如 [0, 5, 10]）
    # 必须逐种子跑，否则实际执行的是 0/1/2 —— 把一个假的种子集合报成真实跑批结果。
    contiguous = seed_list == list(range(seed_list[0], seed_list[0] + len(seed_list)))
    # 样本的真实战报只解析一次：开战生命校准（R2-SIM-1）与战报 uid 对号（Phase 2 修复 1）
    # 都要用它。没有战报时两者都保持 None → 与旧行为逐位相同。
    report_battle = _resolve_real_battle(sample, [])
    try:
        from .lineup import pvp_input                 # 惰性 import：单测不触发
        from .batch import run_batch
    except Exception as e:
        raise EngineUnavailable("引擎模块不可用：%s：%s" % (type(e).__name__, e))
    try:
        # handler_races 必传：6248/6362/6568/6986/7433/7560 等专属处理器只在拿到注册表时才装配，
        # 漏传会让校准集与生产推荐器（webserver.py:3642、recommend_eval.py:1081）口径分裂。
        from .handlers import load_handlers
        handler_races = set(load_handlers())
    except Exception as e:
        raise EngineUnavailable("处理器注册表不可用：%s：%s" % (type(e).__name__, e))
    try:
        # 校准/诊断一律按「未拥有 → 模板 5 降级」装配：背包快照常早于战报，旧行为会把新精灵
        # 整只丢掉（bi_44822651087 丢 7722、全队速度 7669→6201、先手翻转）。推荐器等其它
        # 调用点仍用默认 "drop"（不上阵未拥有精灵的规则不变）。
        # R2-SIM-1（2026-12-05）：战报真实开战 max_hp 校准。样本对应目录有
        # battle-inspection.json（或样本自带 real_battle）时自动提取我方真值；取不到就传 None，
        # 与旧行为逐位相同（默认参数零行为变化）。
        report_hp = (opening_hp_from_report(sample, src, battle=report_battle)
                     if report_battle is not None else None)
        report_units = (report_battle.get("fighters")
                        if isinstance(report_battle, dict) else None)
        # Phase 2 修复 3（2026-12-09）：`--affix-sensitivity` 用显式档位重跑，走 left_spec 的
        # 「显式 > 代码 > 0」优先级链；默认 None 时 left_spec 保持 None，与旧行为逐位相同。
        left_spec = None
        if affix_override is not None:
            left_spec = {"affix": int(affix_override),
                         "scene_plugins_off": [], "scene_plugins_add": []}
        call_kwargs = {"handler_races": handler_races, "unowned_policy": "template",
                       "calibrate_from_report": report_hp or None,
                       "report_units": report_units}
        if left_spec is not None:
            # 只有 --affix-sensitivity 的显式档位才传 left_spec：默认不传时与旧调用逐位相同，
            # 既有断言（`"left_spec" not in kwargs`）与攻方代码口径都不受影响。
            call_kwargs["left_spec"] = left_spec
        inp, warnings, _formation = pvp_input(src, code.strip(), roster, opponent, scene_name,
                                              presets or {}, plugins, **call_kwargs)
        if contiguous:
            runs = [run_batch(inp, plugins, len(seed_list), seed_list[0])]
        else:
            # 逐种子跑（run_batch 内部每场都 deepcopy 输入，重复调用同一份 inp 安全）
            runs = [run_batch(inp, plugins, 1, seed) for seed in seed_list]
    except Exception as e:
        raise EngineUnavailable("引擎运行失败：%s：%s" % (type(e).__name__, e))
    battles = []
    for run in runs:
        battles.extend(row for row in run.get("battles") or []
                       if row.get("error") is None
                       and row.get("winner") in (WINNER_ATTACKER, WINNER_DEFENDER))
    if not battles:
        errors = [row.get("error") for run in runs for row in run.get("battles") or []
                  if row.get("error")]
        raise EngineUnavailable("所有种子都失败%s" % ("（首个错误：%s）" % errors[0] if errors else ""))
    wins = sum(1 for row in battles if row["winner"] == WINNER_ATTACKER)
    total = len(battles)
    # 归因（`diagnose --run-sim`）需要**引擎事件流**才能与真实战报按 (actor, si) 对齐。
    # 此前这里只放 wins/rounds/battles 摘要，`first_skill_divergence` 拿到空 log 就判成
    # 「两端都没有 skill 事件」，3 场真实错判因此全部显示 no_battle_log（Wave 11C Stage 4.3）。
    # 只带**首场**的完整 log：种子再多也只对齐一场，避免把多份 log 混成一条序列。
    first_log = None
    for run in runs:
        found = run.get("first_log")
        if found:
            first_log = found
            break
    # 伴生 uid 归一（Wave 12-B2）：把**开战单位身份**（uid / team / race / slot）随事件流一起带回，
    # 只剩观测所需的 4~5 个字段，不放整份输入。它只进 sim_battle 供诊断对齐，不参与预测。
    units_brief = [{"uid": unit.get("uid"), "team": unit.get("team"),
                    "race_id": unit.get("race_id"), "base_race_id": unit.get("base_race_id"),
                    "slot": unit.get("slot")}
                   for unit in (inp.get("units") or []) if isinstance(unit, dict)]
    return {
        "predicted_win_prob": wins / float(total),
        "wins": wins, "total": total,
        "seeds": [row.get("seed") for row in battles],
        "sim_battle": {"wins": [wins, total - wins], "total": total,
                       "rounds": [row.get("rounds") for row in battles],
                       "reasons": sorted({row.get("reason") for row in battles if row.get("reason")}),
                       "log": first_log,
                       "units": units_brief,
                       "log_note": ("首场（种子 %s）的引擎事件流；归因只对齐这一场"
                                    % (battles[0].get("seed") if battles else None))
                       if first_log else "引擎没有产出事件流",
                       "battles": [{"seed": row.get("seed"), "winner": row.get("winner"),
                                    "rounds": row.get("rounds"), "reason": row.get("reason")}
                                   for row in battles]},
        # 输入侧自检（SIM-2）：背包快照年龄、未拥有降级装配、全队速度与先手。
        # 只读组装结果；diagnose 用它填每个错判场的 roster_age_days / 单位对账 / speed_check。
        "input_check": _input_check_of(roster, sample, inp, runs, warnings),
        "warnings": list(warnings),
    }


# ---------------------------------------------------------------- 评估
def evaluate_calibration(samples, predictor=None, min_samples=GATE_MIN_SAMPLES, min_accuracy=GATE_MIN_ACCURACY,
                         run_sim=False, seeds=(0, 1, 2), engine_runner=None, src=None, plugins=None,
                         presets=None):
    """量化评估 → 结构化结果（指标、分场景、Top-3、Wilson 区间、口径门禁）。

    - predictor(sample)：返回 0~1 数值或 {"predicted_win_prob": …}；
    - run_sim=True：在没有 engine_runner 时用 src + plugins 拼内置引擎运行器
      （缺失则降级成警告，只评估已有预测值）；
    - min_samples / min_accuracy：门禁门槛，比较用 >=。
    """
    samples = list(samples or [])
    rows, skipped, warnings, engine_info = collect_predictions(
        samples, predictor=predictor, run_sim=run_sim, engine_runner=engine_runner, seeds=seeds,
        src=src, plugins=plugins, presets=presets)
    pairs = [(row["prob"], row["actual"]) for row in rows]
    block = _accuracy_block(pairs)
    evaluated = block["evaluated"]
    correct = block["correct"]
    ties = block["ties"]
    accuracy = block["accuracy"]
    low, high = wilson_interval(correct, evaluated)
    gate_status, reference_only, caveat = _gate(evaluated, accuracy, min_samples, min_accuracy)
    by_scene = {}
    for scene in SCENES:
        scene_pairs = [(row["prob"], row["actual"]) for row in rows if row["scene"] == scene]
        scene_block = _accuracy_block(scene_pairs)
        scene_block["brier"] = brier_score(scene_pairs)
        by_scene[scene] = scene_block
    origins = {}
    for row in rows:
        origins[row["origin"]] = origins.get(row["origin"], 0) + 1
    top3 = _top3_block(samples)
    # 2026-12-09：种子数 + 分桶 + 加权 ECE（3 种子时胜率只有 4 个离散值，分桶表是假的）
    seed_count = len(set(int(seed) for seed in (seeds or ()) if _is_int(seed))) or 1
    buckets = calibration_buckets(pairs)
    # 攻方「通灵技是否靠推定」与阵型加成来源：这两项此前只在 warnings 里，报告顶部看不到。
    checks = []
    for row in rows:
        extra = row.get("extra") if isinstance(row.get("extra"), dict) else {}
        check = extra.get("input_check") if isinstance(extra.get("input_check"), dict) else {}
        checks.append(check)
    checks = [item for item in checks if isinstance(item, dict) and item]
    psychic_inferred = sum(1 for item in checks if item.get("attacker_psychic_inferred"))
    affix_sources = {}
    for item in checks:
        source = item.get("attacker_affix_source") or "unknown"
        affix_sources[source] = affix_sources.get(source, 0) + 1
    return {
        "schema_version": SCHEMA_VERSION,
        "total_samples": len(samples),
        "seed_count": int(seed_count),
        "seeds": [int(seed) for seed in (seeds or ()) if _is_int(seed)],
        "calibration_buckets": buckets["buckets"],
        "ece": buckets["ece"],
        "attacker_psychic_inferred": bool(psychic_inferred),
        "attacker_psychic_inferred_count": int(psychic_inferred),
        "attacker_affix_source": affix_sources,
        "evaluated": evaluated,
        "correct": correct,
        "wrong": evaluated - correct - ties,
        "ties": ties,
        "accuracy": accuracy,
        "brier_score": brier_score(pairs),
        "wilson_low": low,
        "wilson_high": high,
        "wilson_z": WILSON_Z,
        "min_samples": min_samples,
        "min_accuracy": min_accuracy,
        "gate_status": gate_status,
        "gate_passed": gate_status == "calibrated",
        "wilson_reference_only": reference_only,
        "caveat": caveat,
        "top3_hits": top3["top3_hits"],
        "top3_evaluated": top3["top3_evaluated"],
        "top3_hit_rate": top3["top3_hit_rate"],
        "by_scene": by_scene,
        "prediction_origins": origins,
        "skipped": skipped,
        "engine": engine_info,
        "warnings": warnings,
        "rows": rows,
    }


# ---------------------------------------------------------------- 战报 / 模拟事件口径

#: `--affix-sensitivity` 的对照组档位（攻方阵型加成）。只做诊断，不改默认求解口径。
AFFIX_SENSITIVITY_VALUES = (3, 6)


def _mean(values):
    """有限数值均值；空列表返回 None（不拿 0 冒充）。"""
    numbers = [float(value) for value in values or () if _is_number(value)]
    return (sum(numbers) / float(len(numbers))) if numbers else None


def affix_sensitivity(samples, src, plugins, presets=None, seeds=(0, 1, 2), scene_names=None,
                      values=AFFIX_SENSITIVITY_VALUES, baseline_probs=None):
    """攻方阵型加成敏感性诊断（Phase 2 修复 3，2026-12-09；**只有 `--affix-sensitivity` 才调用**）。

    背景：求解器在未显式指定 `--affix` 时默认按守阵同款，而战报反编缺失时写 `a=0`；
    Phase 1 实测 `affix ∈ {0,3,6}` 非单调且会真实翻转胜负。这里只对「代码里**真的写了**
    `a=0`」的已评估样本（`affix_source == "code"`），用同组 seeds 额外跑 `a=3` / `a=6`，
    给出受影响场次、`Δwin_rate`（我方预测胜率均值 − a=0 基线均值）与胜负翻转场次列表。

    默认不调用 = **零性能开销**；本函数不写盘、不抛异常（逐场失败写进 `by_value.errors`）。
    """
    samples = list(samples or ())
    seed_list = [int(seed) for seed in (seeds or ()) if _is_int(seed)] or [0]
    values = [int(value) for value in (values or ()) if _is_int(value)]
    baseline_probs = baseline_probs if isinstance(baseline_probs, dict) else {}
    warnings = []
    rows = []
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        affix = attacker_affix_of(sample)
        source = _affix_source_of(sample)
        if source != "code" or affix != 0:
            continue                                   # 只诊断「代码里真的写了 a=0」的样本
        sample_id = sample.get("sample_id") or "样本%d" % (len(rows) + 1)
        row = {"sample_id": sample_id, "actual_winner": sample.get("actual_winner"),
               "attacker_affix": affix, "attacker_affix_source": source,
               "baseline_prob": None, "by_value": {}}
        base = baseline_probs.get(sample_id)
        if not _is_number(base):
            try:
                reply = engine_predict(sample, src=src, plugins=plugins, presets=presets,
                                       seeds=seed_list, scene_names=scene_names)
                base = reply.get("predicted_win_prob")
            except Exception as e:                     # noqa: BLE001 - 诊断失败不中断整批
                row["error"] = "%s：%s" % (type(e).__name__, e)
                base = None
        row["baseline_prob"] = float(base) if _is_number(base) else None
        if row["baseline_prob"] is None:
            warnings.append("%s：拿不到 a=0 基线预测，已跳过敏感性对照" % sample_id)
            rows.append(row)
            continue
        for value in values:
            try:
                reply = engine_predict(sample, src=src, plugins=plugins, presets=presets,
                                       seeds=seed_list, scene_names=scene_names,
                                       affix_override=value)
                row["by_value"][str(value)] = float(reply.get("predicted_win_prob"))
            except Exception as e:                     # noqa: BLE001 - 逐档失败只记这一场
                row["by_value"][str(value)] = None
                row.setdefault("errors", {})[str(value)] = "%s：%s" % (type(e).__name__, e)
        rows.append(row)
    affected = [row["sample_id"] for row in rows]
    baseline_values = [row.get("baseline_prob") for row in rows]
    baseline_mean = _mean(baseline_values)
    by_value = {}
    for value in values:
        key = str(value)
        probs = [row["by_value"].get(key) for row in rows]
        value_mean = _mean(probs)
        pairs = [(row.get("baseline_prob"), row["by_value"].get(key)) for row in rows
                 if _is_number(row.get("baseline_prob")) and _is_number(row["by_value"].get(key))]
        flips = []
        for row in rows:
            base_prob = row.get("baseline_prob")
            value_prob = row["by_value"].get(key)
            if not (_is_number(base_prob) and _is_number(value_prob)):
                continue
            try:
                base_winner = predicted_winner(base_prob)
                value_winner = predicted_winner(value_prob)
            except ValueError:
                continue
            if base_winner != value_winner:
                flips.append({"sample_id": row["sample_id"],
                              "baseline_winner": base_winner, "value_winner": value_winner,
                              "baseline_prob": float(base_prob), "value_prob": float(value_prob)})
        errors = {row["sample_id"]: row["errors"][key] for row in rows
                  if isinstance(row.get("errors"), dict) and key in row["errors"]}
        by_value[key] = {
            "evaluated": len(pairs),
            "mean_win_rate": value_mean,
            "delta_win_rate": ((value_mean - baseline_mean)
                               if (value_mean is not None and baseline_mean is not None) else None),
            "flips": flips,
            "flip_count": len(flips),
            "errors": errors,
        }
    if not rows:
        warnings.append("没有「战报代码里真的写了 a=0」的已评估样本，敏感性对照为空")
    return {
        "enabled": True,
        "values": values,
        "seeds": seed_list,
        "affix_source": "code",
        "base_affix": 0,
        "affected": affected,
        "affected_count": len(affected),
        "baseline": {"evaluated": len(rows), "mean_win_rate": baseline_mean},
        "by_value": by_value,
        "rows": rows,
        "warnings": warnings,
        "note": ("Δwin_rate = 该档位下我方预测胜率均值 − a=0 基线均值（正 = 更看好我方）；"
                 "与本报告主口径（按战报代码 a=0 装配）不是同一套假设，不能直接互比胜负"),
    }
def _uid_text(team_id, fighter_id):
    """队:号 形式的 uid；任一项缺失时 None（不拼半个 uid）。"""
    team = _as_int(team_id)
    fighter = _as_int(fighter_id)
    if team is None or fighter is None:
        return None
    return "%d:%d" % (team, fighter)


def _attack_total(attack):
    """战报攻击结构 → 伤害合计：优先 total_hp，否则把 segments 的 hp 相加。"""
    if not isinstance(attack, dict):
        return None
    if _is_number(attack.get("total_hp")):
        return float(attack["total_hp"])
    segments = attack.get("segments")
    if isinstance(segments, list) and segments:
        values = [segment.get("hp") for segment in segments if isinstance(segment, dict)]
        values = [value for value in values if _is_number(value)]
        if values:
            return float(sum(values))
    return None


def _attack_shield(attack):
    """战报攻击结构 → 灵盾伤害合计：优先 total_shield，否则把 segments 的 shield 相加。"""
    if not isinstance(attack, dict):
        return None
    if _is_number(attack.get("total_shield")):
        return abs(float(attack["total_shield"]))
    segments = attack.get("segments")
    if isinstance(segments, list) and segments:
        values = [segment.get("shield") for segment in segments if isinstance(segment, dict)]
        values = [value for value in values if _is_number(value)]
        if values:
            return abs(float(sum(values)))
    return None


def _target_deals_damage(target):
    """目标是否真的吃到生命/灵盾伤害（纯状态、增益、回气、触发记录都不算）。

    战报的 `targets` 与引擎的「伤害」事件口径不同：战报一条技能记录会把**所有被技能选中**的单位
    （含只挂状态、只回气、只触发效果的）都列进 `trl[]`，直接数 `targets` 会把 6~13 个状态目标
    误读成「真实打了 13 个目标」。判定实际打击面只能看数值段。
    """
    if not isinstance(target, dict):
        return False
    for key in ("damage", "shield"):
        value = target.get(key)
        if _is_number(value) and abs(float(value)) > 0:
            return True
    return False


def _damage_target_count(records):
    """一组目标里「真的有伤害」的数量。"""
    return sum(1 for target in records or [] if _target_deals_damage(target))


def _statuses_of(action):
    """战报 action 里的状态变化摘要（只取能拿到的名称，取不到时返回 []）。"""
    names = []
    for change in action.get("changes") or []:
        if not isinstance(change, dict):
            continue
        normalized = change.get("normalized")
        if isinstance(normalized, dict):
            name = normalized.get("name") or normalized.get("status")
            if isinstance(name, str) and name and name not in names:
                names.append(name)
    return names


def _report_skill_records(actions, roles=None):
    """真实战报 actions → 按顺序的 skill 记录（只保留 kind == "skill"）。

    `roles` 可选：`{uid: (team, base_race_id, slot)}`（见 `_real_fighter_roles`）。
    传了就顺带记 `role_key`，供 `first_skill_divergence` 做伴生 uid 归一；
    不传时行为与旧版逐字一致（只多一个恒为 None 的字段）。

    Wave 13B（纯观测层）补 `skipped`：战报 `execute_code == -1`（服务端原始返回码 `ses == -1`）
    表示这次技能没有成功执行（空放，通常是 [灵力枷锁]/[无法行动]）。模拟侧同一时点是引擎的
    「跳过出手」事件 —— 两者是同一个空放回合，观测层必须对齐，否则每个空放都会被误报成
    「行动者分叉」（Wave 13 专题 1.2：`bi_44723417995` 第 5 手）。这里只**记录**事实，
    不改变任何预测值与过滤条件；两个字段都读不到时 `skipped=False`（与旧版逐字一致）。
    """
    records = []
    for action in actions or []:
        if not isinstance(action, dict) or action.get("kind") != "skill":
            continue
        source = action.get("source") or {}
        raw = action.get("raw") or {}
        actor = _uid_text(source.get("team_id", raw.get("cti")), source.get("fighter_id", raw.get("cci")))
        si = _as_int(action.get("skill_id", raw.get("si")))
        # 空放标记：优先 action.execute_code，其次原始记录 raw.ses；都读不到时 None（= 不知道）
        execute_code = _as_int(action.get("execute_code"))
        if execute_code is None:
            execute_code = _as_int(raw.get("ses"))
        targets = []
        for target in action.get("targets") or []:
            if not isinstance(target, dict):
                continue
            targets.append({
                "uid": _uid_text(target.get("team_id"), target.get("fighter_id")),
                "damage": _attack_total(target.get("attack")),
                "shield": _attack_shield(target.get("attack")),
                "hp": target.get("reported_hp"),
                "vigour": target.get("reported_vigour"),
                "hit": target.get("hit"), "critical": target.get("critical"),
                "block": target.get("block"), "immune": target.get("immunity"),
            })
        records.append({"index": len(records), "actor": actor, "si": si,
                        "vigour": source.get("reported_vigour"),
                        "round": action.get("reported_round_number"),
                        "targets": targets, "damage_targets": _damage_target_count(targets),
                        "statuses": _statuses_of(action),
                        "skipped": execute_code == -1, "execute_code": execute_code,
                        "role_key": (roles or {}).get(actor)})
    return records


def _sim_skill_records(log, roles=None):
    """引擎 result["log"] → 按顺序的出手记录（type == "出手"，后随同 actor 的伤害事件）。

    `roles` 可选：`{uid: (team, base_race_id, slot)}`（见 `_sim_unit_roles`）；
    不传时与旧版逐字一致。

    Wave 13B（纯观测层）：`type == "跳过出手"`（引擎 `_skip_action` 判定无法行动）也收成
    一条**空放记录**（`skipped=True`、`si=None`、无目标），与战报侧 `ses == -1` 的空放一一
    对应。该记录不接管后续「伤害」「状态」事件（`current` 置空），因此对没有空放的日志，
    输出与旧版逐字相同。
    """
    records = []
    current = None
    for event in log or []:
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "出手":
            current = {"index": len(records), "actor": event.get("actor"),
                       "si": _as_int(event.get("skill_id")), "vigour": event.get("vigour"),
                       "round": event.get("round"), "targets": [], "damage_targets": 0,
                       "statuses": [], "skipped": False,
                       "role_key": (roles or {}).get(event.get("actor"))}
            records.append(current)
            continue
        if kind == "跳过出手":              # 空放：与战报 ses == -1 同一时点（Wave 13B）
            unit = event.get("unit")
            current = None
            records.append({"index": len(records), "actor": unit, "si": None, "vigour": None,
                            "round": event.get("round"), "targets": [], "damage_targets": 0,
                            "statuses": [], "skipped": True,
                            "skip_reason": event.get("reason"),
                            "role_key": (roles or {}).get(unit)})
            continue
        if current is None:
            continue
        if kind == "伤害" and event.get("actor") == current["actor"]:
            current["targets"].append({
                "uid": event.get("target"), "damage": event.get("value"),
                "shield": event.get("shield_damage"), "hp": event.get("hp_after"),
                "vigour": None, "critical": event.get("critical"), "block": event.get("block"),
                "immune": event.get("immune"),
            })
        elif kind == "状态" and event.get("unit") == current["actor"]:
            name = event.get("name")
            if isinstance(name, str) and name and name not in current["statuses"]:
                current["statuses"].append(name)
    for record in records:                        # 「伤害」事件已按数值判断是否真的造成伤害
        record["damage_targets"] = _damage_target_count(record["targets"])
    return records


# ---------------------------------------------------------------- 伴生 uid 归一（Wave 12-B2）
def base_of_mapping(src):
    """官方资源 → `{raceId: 本体 raceId}`（沿图鉴 `groupRaceId` 链到根）。

    只读 `src["dictionary"]`；没有图鉴时返回空字典 —— 调用方据此回落到原始 `race_id`，
    保证不依赖重资源（单测里 src 常为 None）也能干净退化。
    """
    dictionary = (src or {}).get("dictionary") if isinstance(src, dict) else None
    if not isinstance(dictionary, dict):
        return {}
    records = {}
    for key, record in dictionary.items():
        if not isinstance(record, dict):
            continue
        race = _as_int(record.get("raceId"))
        if race is None:
            race = _as_int(key)
        if race is None:
            continue
        records[race] = record
    out = {}
    for race in records:
        current = race
        seen = set()
        while current in records:
            seen.add(current)
            group = _as_int(records[current].get("groupRaceId"))
            if not group or group in seen:
                break
            current = group
        out[race] = current
    return out


def _role_key(team, race_id, slot, base_of=None):
    """角色映射键 `(team, base_race_id, slot)`：缺图鉴时 base 退回原始 raceId；缺任一项返回 None。"""
    team = _as_int(team)
    race = _as_int(race_id)
    slot = _as_int(slot)
    if team is None or race is None or slot is None:
        # slot 缺失时不建键：避免「同队同本体」被误并成同一角色
        return None
    return (team, (base_of or {}).get(race, race), slot)


def _slot_of_fighter(fighter):
    """战报 fighter → 格子编号：优先显式 slot，其次 position(x, y)（与 inputs.slot_from_xy 同口径）。"""
    slot = _as_int(fighter.get("slot"))
    if slot is not None:
        return slot
    position = fighter.get("position")
    if isinstance(position, dict):
        x, y = _as_int(position.get("x")), _as_int(position.get("y"))
        if x is not None and y is not None:
            return y * 3 + x
    return None


def _real_fighters(battle):
    """真实战报 → 开战 fighters 列表（顶层或 battles[0]，两处都兼容）。"""
    if not isinstance(battle, dict):
        return []
    fighters = battle.get("fighters")
    if isinstance(fighters, list):
        return fighters
    battles = battle.get("battles")
    if isinstance(battles, list):
        for item in battles:
            if isinstance(item, dict) and isinstance(item.get("fighters"), list):
                return item["fighters"]
    return []


def _real_fighter_roles(battle, base_of=None):
    """真实战报 `fighters` → `{uid: (team, base_race_id, slot)}`（uid 形如 `0:2217`）。"""
    roles = {}
    for fighter in _real_fighters(battle):
        if not isinstance(fighter, dict):
            continue
        uid = _uid_text(fighter.get("team_id"), fighter.get("fighter_id"))
        if uid is None:
            continue
        key = _role_key(fighter.get("team_id"),
                        fighter.get("race_id", fighter.get("raceId")),
                        _slot_of_fighter(fighter), base_of)
        if key is not None:
            roles[uid] = key
    return roles


def _sim_unit_roles(units, log=None, base_of=None):
    """模拟侧 `{uid: (team, base_race_id, slot)}`：输入 units + 引擎「伴生」事件。

    输入 units 覆盖开战单位；引擎自建的伴生 uid（`0:2181#异灵`、`0:2216#克隆1`）不在输入里，
    由日志里的「伴生」事件补出（事件带 unit / race_id / slot）。任一侧都取不到身份时不建键，
    归一退回「字面 uid 相同」的老口径。
    """
    roles = {}
    for unit in units or []:
        if not isinstance(unit, dict):
            continue
        uid = unit.get("uid")
        if not isinstance(uid, str) or not uid:
            continue
        team = unit.get("team")
        if _as_int(team) is None:
            team = _as_int(str(uid).split(":")[0])
        race = unit.get("base_race_id")
        if _as_int(race) is None:
            race = unit.get("race_id")
        key = _role_key(team, race, unit.get("slot"), base_of)
        if key is not None:
            roles[uid] = key
    for event in log or []:
        if not isinstance(event, dict) or event.get("type") != "伴生":
            continue
        uid = event.get("unit")
        if not isinstance(uid, str) or not uid:
            continue
        team = _as_int(str(uid).split(":")[0])
        key = _role_key(team, event.get("race_id"), event.get("slot"), base_of)
        if key is not None:
            roles[uid] = key
    return roles


def _same_action_record(left, right, real_roles=None, sim_roles=None):
    """两条出手记录是否同一行动：字面相同直接算；否则按 (team, base_race_id, slot) + si 归一。

    归一分支只放行「至少一方是引擎自建伴生 uid（含 `#`）」或「同队同角色」的配对 ——
    角色键本身带 team，因此等价于「同一队、同一本体、同一格子、同一技能号」。
    已知边界：异灵与持有者同格，若一方是持有者、另一方是异灵且技能号相同，也会判为同一行动
    （「同队同角色」口径的固有近似；只影响观测层分叉定位，不影响任何预测值）。
    """
    # Wave 13B：空放对齐（纯观测层）。真实 `ses == -1` 的空放与模拟的「跳过出手」是同一个
    # 空放回合：真实侧带技能号（服务端记下了它本想放的技能）、模拟侧 si 为 None，字面永远不同。
    # 这段必须**排在字面比较之前**：真实空放、模拟真的出了手时，字面 (actor, si) 可能相同，
    # 但那是真差异（模拟没把这次出手判成空放），必须照旧报分叉。
    left_skipped = bool(left.get("skipped"))
    right_skipped = bool(right.get("skipped"))
    if left_skipped or right_skipped:
        if left_skipped != right_skipped:       # 一侧空放、另一侧真出手 ⇒ 分叉（不猜）
            return False
        left_uid = left.get("actor") or ""
        right_uid = right.get("actor") or ""
        if left_uid and left_uid == right_uid:
            return True
        left_key = (real_roles or {}).get(left.get("actor"))
        right_key = (sim_roles or {}).get(right.get("actor"))
        return left_key is not None and left_key == right_key
    if (left.get("actor"), left.get("si")) == (right.get("actor"), right.get("si")):
        return True
    if left.get("si") is None or right.get("si") is None or left.get("si") != right.get("si"):
        return False
    left_key = (real_roles or {}).get(left.get("actor"))
    right_key = (sim_roles or {}).get(right.get("actor"))
    if left_key is None or right_key is None or left_key != right_key:
        return False
    left_uid = left.get("actor") or ""
    right_uid = right.get("actor") or ""
    return "#" in left_uid or "#" in right_uid or left_key[0] == right_key[0]


def _sim_units_of(sim_battle):
    """模拟战报里可选携带的输入单位摘要（引擎路径会写 `units`；旧数据没有时返回 []）。"""
    if not isinstance(sim_battle, dict):
        return []
    units = sim_battle.get("units")
    return units if isinstance(units, list) else []


def _actor_role_info(left, right, real_roles, sim_roles):
    """分叉字典的归一字段：`real_actor` / `sim_actor` / `actor_role_key` / `actor_roles`。"""
    real_uid = (left or {}).get("actor")
    sim_uid = (right or {}).get("actor")
    real_key = (real_roles or {}).get(real_uid) if real_uid else None
    sim_key = (sim_roles or {}).get(sim_uid) if sim_uid else None
    common = list(real_key) if (real_key is not None and real_key == sim_key) else None
    return {"real_actor": real_uid, "sim_actor": sim_uid, "actor_role_key": common,
            "actor_roles": {"real": list(real_key) if real_key else None,
                            "sim": list(sim_key) if sim_key else None}}


def _actions_of(battle):
    """真实战报入参 → actions 列表（支持 {"actions": [...]}、{"battle": {...}} 与裸列表）。"""
    if isinstance(battle, list):
        return battle
    if not isinstance(battle, dict):
        return []
    if isinstance(battle.get("actions"), list):
        return battle["actions"]
    inner = battle.get("battle")
    if isinstance(inner, dict) and isinstance(inner.get("actions"), list):
        return inner["actions"]
    return []


def _log_of(battle):
    """模拟战报入参 → 引擎日志（支持 {"log": [...]}、{"battles": [{"log": …}]} 与裸列表）。"""
    if isinstance(battle, list):
        return battle
    if not isinstance(battle, dict):
        return []
    if isinstance(battle.get("log"), list):
        return battle["log"]
    battles = battle.get("battles")
    if isinstance(battles, list) and battles and isinstance(battles[0], dict):
        return battles[0].get("log") or []
    return []


def _sum_field(records, key):
    """一组目标的某个数值字段求和；全都没有数值时 None。"""
    values = [record.get(key) for record in records if _is_number(record.get(key))]
    if not values:
        return None
    return float(sum(values))


def _compare_skill_records(real, sim):
    """两条出手记录 → 可比字段表（取不到写 None 并注明）。"""
    real_targets = [target.get("uid") for target in (real or {}).get("targets") or []]
    sim_targets = [target.get("uid") for target in (sim or {}).get("targets") or []]
    real_targets = [uid for uid in real_targets if uid]
    sim_targets = [uid for uid in sim_targets if uid]
    return [
        {"field": "行动者", "real": (real or {}).get("actor"), "sim": (sim or {}).get("actor")},
        {"field": "技能号", "real": (real or {}).get("si"), "sim": (sim or {}).get("si")},
        {"field": "空放", "real": bool((real or {}).get("skipped")),
         "sim": bool((sim or {}).get("skipped")),
         "note": "战报 execute_code/ses == -1 = 这次技能没有成功执行；模拟侧对应引擎「跳过出手」事件"},
        {"field": "出手前气势", "real": (real or {}).get("vigour"), "sim": (sim or {}).get("vigour")},
        {"field": "目标", "real": real_targets or None, "sim": sim_targets or None,
         "note": ("含纯状态/增益目标，不能当打击面；实际打击面看下一行"
                  if (real_targets and sim_targets) else "至少一侧没有目标记录")},
        {"field": "有伤害目标数", "real": _damage_target_count((real or {}).get("targets") or []),
         "sim": _damage_target_count((sim or {}).get("targets") or []),
         "note": "只数有生命/灵盾伤害的目标（战报 targets 会把纯状态目标一起列出）"},
        {"field": "总伤害", "real": _sum_field((real or {}).get("targets") or [], "damage"),
         "sim": _sum_field((sim or {}).get("targets") or [], "damage")},
        {"field": "灵盾伤害", "real": _sum_field((real or {}).get("targets") or [], "shield"),
         "sim": _sum_field((sim or {}).get("targets") or [], "shield")},
        {"field": "目标生命", "real": {target.get("uid"): target.get("hp")
                                     for target in (real or {}).get("targets") or []
                                     if target.get("uid")} or None,
         "sim": {target.get("uid"): target.get("hp")
                 for target in (sim or {}).get("targets") or [] if target.get("uid")} or None},
        {"field": "目标气势", "real": {target.get("uid"): target.get("vigour")
                                     for target in (real or {}).get("targets") or []
                                     if target.get("uid") and _is_number(target.get("vigour"))} or None,
         "sim": None, "note": "引擎伤害事件不带目标气势，模拟侧记为未取到"},
        {"field": "状态", "real": (real or {}).get("statuses") or None,
         "sim": (sim or {}).get("statuses") or None,
         "note": "战报取 action.changes 的状态名、模拟取同 actor 的「状态」事件；口径不完全可比"},
    ]


def first_skill_divergence(real_battle, sim_battle, base_of=None, units=None):
    """按 (actor, si) 逐行对齐，定位首个分叉点。

    - 真实侧只用 kind == "skill" 的 action；模拟侧只用 type == "出手" 的事件；
    - 两边都空 → {"found": False, "reason": "两端都没有 skill 事件"}；
    - 长度不同、前缀相同 → 以多出来那一条为分叉，diverged_field = "length"；
    - 返回体含 index（0 基）、actor、real/sim（含 si 与目标/伤害/灵盾/气势）、
      diverged_field、fields（逐字段对照表）。

    2026-12-03 Wave12-B2（纯观测层）：引擎自建的伴生 uid（`0:2181#异灵`、`0:2216#克隆1`）
    与真实战报里的 uid（`0:2210`、`0:2217`）字面不同，旧口径会把同一个异灵/克隆体的同一行动
    误报成「行动者分叉」。现在按 `(team, base_race_id, slot)` + `si` 归一：
    真实侧映射由战报 `fighters` 得出，模拟侧由 `units`（开战输入）+ 日志「伴生」事件得出。
    `base_of` 缺省时不归并皮肤（退回原始 race_id），也不影响任何预测值。

    返回体在原有字段之外补 `real_actor` / `sim_actor` / `actor_role_key` / `actor_roles`，
    原有消费者与既有断言全部不变。
    """
    roles_real = _real_fighter_roles(real_battle, base_of)
    roles_sim = _sim_unit_roles(units if units is not None else _sim_units_of(sim_battle),
                                _log_of(sim_battle), base_of)
    real = _report_skill_records(_actions_of(real_battle), roles_real)
    sim = _sim_skill_records(_log_of(sim_battle), roles_sim)
    if not real and not sim:
        return {"found": False, "index": None, "actor": None, "real": None, "sim": None,
                "diverged_field": None, "fields": [], "reason": "两端都没有 skill 事件",
                "real_actor": None, "sim_actor": None, "actor_role_key": None,
                "actor_roles": {"real": None, "sim": None}}
    # 次序对齐（阶段一修复 3）：相邻两手互换（连携与异灵随从次序颠倒）时记一条 order 分叉并继续对齐，
    # 不再把次序差异误报成「行动者不同」。empty 口径与 _same_action_record 同源。
    order_swap = None
    for index in range(min(len(real), len(sim))):
        left, right = real[index], sim[index]
        if order_swap is None and index + 1 < min(len(real), len(sim)):
            nxt_l, nxt_r = real[index + 1], sim[index + 1]
            if (not _same_action_record(left, right, roles_real, roles_sim)
                    and _same_action_record(left, nxt_r, roles_real, roles_sim)
                    and _same_action_record(nxt_l, right, roles_real, roles_sim)):
                order_swap = {"found": True, "index": index,
                              "actor": left.get("actor") or right.get("actor"),
                              "real": left, "sim": right, "diverged_field": "order",
                              "fields": _compare_skill_records(left, right),
                              "reason": "相邻两手次序颠倒（真机 %s→%s，模拟 %s→%s），按角色续对齐"
                                        % (left.get("actor"), nxt_l.get("actor"),
                                           right.get("actor"), nxt_r.get("actor"))}
                order_swap.update(_actor_role_info(left, right, roles_real, roles_sim))
                # 第一手已记分叉；第二手是同一互换的另一半，一并跳过继续往后对齐
                return order_swap
        if _same_action_record(left, right, roles_real, roles_sim):
            continue
        field = "actor" if left.get("actor") != right.get("actor") else "si"
        out = {"found": True, "index": index, "actor": left.get("actor") or right.get("actor"),
               "real": left, "sim": right, "diverged_field": field,
               "fields": _compare_skill_records(left, right), "reason": None}
        out.update(_actor_role_info(left, right, roles_real, roles_sim))
        return out
    if len(real) != len(sim):
        index = min(len(real), len(sim))
        left = real[index] if index < len(real) else None
        right = sim[index] if index < len(sim) else None
        out = {"found": True, "index": index,
               "actor": (left or right or {}).get("actor"),
               "real": left, "sim": right, "diverged_field": "length",
               "fields": _compare_skill_records(left or {}, right or {}),
               "reason": "真实侧 %d 条、模拟侧 %d 条，第 %d 条起只有一侧有记录"
                         % (len(real), len(sim), index)}
        out.update(_actor_role_info(left, right, roles_real, roles_sim))
        return out
    if order_swap is not None:
        return order_swap
    out = {"found": False, "index": None, "actor": None, "real": None, "sim": None,
           "diverged_field": None, "fields": [],
           "reason": "两端的 (actor, si) 序列完全一致（共 %d 条）" % len(real)}
    out.update(_actor_role_info(None, None, roles_real, roles_sim))
    return out


# ---------------------------------------------------------------- 插件索引与待验证清单
def _plugin_status(plugin):
    """插件状态（缺字段时 None）。"""
    return plugin.get("status") if isinstance(plugin, dict) else None


def _source_skill_id(plugin, key="skill_id"):
    """插件 source 里的技能号（缺失时 None）。"""
    source = (plugin or {}).get("source")
    if isinstance(source, dict):
        return _as_int(source.get(key))
    return None


def _spirit_races(plugin_id, plugin):
    """精灵插件 → 它覆盖的种族号列表（id 里的 精灵:<race>:<名> 与 register[].races）。"""
    races = []
    if isinstance(plugin_id, str) and plugin_id.startswith("精灵:"):
        parts = plugin_id.split(":")
        if len(parts) >= 2:
            race = _as_int(parts[1])
            if race is not None:
                races.append(race)
    for item in (plugin or {}).get("register") or []:
        if not isinstance(item, dict):
            continue
        for race in item.get("races") or []:
            number = _as_int(race)
            if number is not None and number not in races:
                races.append(number)
    return races


def plugin_index(plugins):
    """插件库 → {"spirits": {race: [entry]}, "heroes": {sid: entry}, "elements": {sid: entry}}。"""
    spirits = {}
    heroes = {}
    elements = {}
    for plugin_id, plugin in (plugins or {}).items():
        if not isinstance(plugin, dict):
            continue
        pid = plugin.get("id") or plugin_id
        entry = {"id": pid, "name": plugin.get("name") or pid, "status": _plugin_status(plugin)}
        if isinstance(pid, str) and pid.startswith("精灵:"):
            for race in _spirit_races(pid, plugin):
                spirits.setdefault(race, []).append(entry)
        elif isinstance(pid, str) and pid.startswith("英雄技:"):
            skill_id = _as_int(pid.split(":", 1)[1]) or _source_skill_id(plugin)
            if skill_id is not None:
                heroes[skill_id] = entry
        elif isinstance(pid, str) and pid.startswith("元素技:"):
            skill_id = _as_int(pid.split(":", 1)[1]) or _source_skill_id(plugin)
            if skill_id is not None:
                elements[skill_id] = entry
    return {"spirits": spirits, "heroes": heroes, "elements": elements}


def _ids_in_value(value, low, high, keys=None):
    """从一个值里取落在 [low, high] 的编号（支持 int / 字符串 / 列表 / 对象）。"""
    found = []

    def visit(item, depth):
        if depth > 5 or item is None or isinstance(item, bool):
            return
        if _is_int(item):
            if low <= item <= high:
                found.append(item)
            return
        if isinstance(item, str):
            for chunk in re.split(r"[^0-9]+", item):
                if chunk:
                    number = int(chunk)
                    if low <= number <= high:
                        found.append(number)
            return
        if isinstance(item, (list, tuple)):
            for child in item:
                visit(child, depth + 1)
            return
        if isinstance(item, dict):
            allowed = keys or ("id", "skill_id", "sid", "s", "hero", "heroes", "element_skill",
                               "element_skill_id", "hero_skill", "hero_skill_id", "tsd", "ts")
            for key, child in item.items():
                if str(key) in allowed:
                    visit(child, depth + 1)

    visit(value, 0)
    return found


def _race_id(value):
    """单值 → 有效种族号；空、非数字与 <=0 的占位（0 / -1）一律 None。"""
    race = _as_int(value)
    return race if race is not None and race > 0 else None


def _races_of_units(value):
    """单位列表 / 单个单位 / 编号列表 → 种族号列表。

    键优先级 `RACE_KEYS`：`race_id` / `raceId` / `race`（`attacker_lineup.units` 等内部形状）
    与 **`r`**（`opponents.py` / `live.py` 产出的对手原始记录 `{id, r}` 与 `cf.ps[]`
    `{p, r}` 形状）。空、非数字与 <=0 的占位（0 / -1）跳过，不当作种族号。
    """
    races = []
    items = value if isinstance(value, (list, tuple)) else [value]
    for unit in items:
        race = None
        if isinstance(unit, dict):
            for key in RACE_KEYS:
                if key in unit:
                    race = _race_id(unit[key])
                    if race is not None:
                        break
            if race is None and isinstance(unit.get("spec"), dict):
                spec = unit["spec"]
                race = _race_id(spec.get("race_id")) or _race_id(spec.get("r"))
        else:
            race = _race_id(unit)
        if race is not None and race not in races:
            races.append(race)
    return races


def _formation_payload(code):
    """AQ…LEGEND 阵型代码 → 解码后的 dict；缺解码器、格式不对或解码失败返回 None。

    只用于归因提取（我方出战的 `ps[].r` 与解码结果里可能带的英雄技/元能技），
    不参与校验，也绝不因为解码失败把样本判成非法（`validate_sample` 另有口径）。
    """
    if not isinstance(code, str) or not code.strip():
        return None
    decode = _formation_decoder()
    if decode is None:
        return None
    try:
        payload = decode(code.strip())
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def _skill_ids(value, low, high, keys=None):
    """在任意结构里按编号段取技能号（薄封装，统一用 `_ids_in_value` 的既有口径）。"""
    return _ids_in_value(value, low, high, keys=keys)


def _dedupe(values):
    """保序去重。"""
    out = []
    for value in values:
        if value not in out:
            out.append(value)
    return out


def _record_race_map(records):
    """`defender.records` → `{实例id: 种族id}`（`{实例id: 记录}` 与列表两种形态都兼容）。

    实例 id 取记录字典的键（真实抓包的 `records` 是 `{1504: {...}}`），单个记录里的
    `id` 作兜底（列表形态）；种族 id 按 `RACE_KEYS` 取（真实记录用 `r`），`<=0` 的
    占位与无法识别的值跳过。
    """
    mapping = {}
    if isinstance(records, dict):
        items = list(records.items())
    elif isinstance(records, list):
        items = [(None, record) for record in records]
    else:
        return mapping
    for key, record in items:
        if not isinstance(record, dict):
            continue
        instance = _as_int(key) if key is not None else None
        if instance is None:
            instance = _as_int(record.get("id"))
        race = None
        for name in RACE_KEYS:
            if name in record:
                race = _race_id(record[name])
                if race is not None:
                    break
        if instance is None or race is None:
            continue
        mapping[instance] = race
    return mapping


def _races_of_formation(formation, records=None):
    """阵型对象（对手 `cf` 或阵型代码解码结果）→ 种族号列表。

    `ps` 有两种形态，语义不同，绝不能混：

    1. **`list[dict]`**（`live.py` 的轻量阵型、`formation_code.decode()` 的结果，形如
       `[{"p": 0, "r": 7433}]`）：元素里的 `"r"` 就是**种族号**，直接按 `RACE_KEYS` 取；
    2. **字符串**（真实 `16_6_2` / `16_24_F` 报文里的 `cf.ps`，形如
       `"1504#1801#0#0#0#0#0#0#0"`）：里面是**精灵实例 ID**，不是种族号。真实报文把
       种族号放在 `records[实例id]["r"]` 里，所以这里必须经 `records` 建「实例 → 种族」
       映射来解析；没有 `records` 时**返回空列表**（宁可少归因，也不能把实例 ID 当种族号
       混进种族列表——四位数实例 ID 会命中无关精灵插件，造成假归因）。
    """
    if not isinstance(formation, dict):
        return []
    ps = formation.get("ps")
    if isinstance(ps, str):
        mapping = _record_race_map(records)
        if not mapping:
            return []
        races = []
        for part in ps.split("#"):
            race = mapping.get(_as_int(part))
            if race is not None and race not in races:
                races.append(race)
        return races
    return _races_of_units(ps)


def _defender_records(defender):
    """`defender.records` → 列表（`{实例id: 记录}` 与列表两种形态都兼容）。"""
    if not isinstance(defender, dict):
        return []
    records = defender.get("records")
    if isinstance(records, dict):
        records = list(records.values())
    if not isinstance(records, list):
        return []
    return [record for record in records if isinstance(record, dict)]


def battle_units(sample):
    """样本 → 双方出战种族、英雄技/元能技候选、防御之力（只做归因，不参与校验）。

    三类来源合并去重（缺哪类就跳过哪类，不报错）：

    1. **我方**：`attacker_lineup`（units/races + hero/heroes/element_skill），以及只提供
       必填 `attacker_formation_code` 时由 `formation_code.decode` 解出的 `ps[].r`
       与解码结果里可能带的英雄技/元能技（`hs` / `tsd` 等，存在才取）；
    2. **敌方**：`defender.units` / `races`、`defender.records`（`{实例id: {id, r}}` 或列表）、
       `defender.cf.ps[]`（`{p, r}` 形态）以及守阵英雄技 `cf.hs`、元能技 `cf.tsd`；
    3. **真实战报** `real_battle.fighters`（race_id + team_id）。

    真实 PVP 样本（`opponents.py` / `live.py` 同构）里种族号全在 `"r"` 上、英雄技在
    `cf.hs` 上，所以这两处必须读；`<=0` 的占位（0 / -1）不算种族。
    """
    sample = sample or {}
    attacker = []
    defender = []
    lineup = sample.get("attacker_lineup")
    if isinstance(lineup, dict):
        attacker.extend(_races_of_units(lineup.get("units")))
        attacker.extend(_races_of_units(lineup.get("races")))
    formation = _formation_payload(sample.get("attacker_formation_code"))
    attacker.extend(_races_of_formation(formation))
    defender_data = sample.get("defender")
    cf = defender_data.get("cf") if isinstance(defender_data, dict) else None
    records = _defender_records(defender_data)
    if isinstance(defender_data, dict):
        defender.extend(_races_of_units(defender_data.get("units")))
        defender.extend(_races_of_units(defender_data.get("races")))
        defender.extend(_races_of_units(records))
        # 字符串 cf.ps 里是实例 ID，必须经 records 的「实例 → 种族」映射解析
        defender.extend(_races_of_formation(cf, records))
    real = sample.get("real_battle")
    if isinstance(real, dict):
        for fighter in real.get("fighters") or []:
            if not isinstance(fighter, dict):
                continue
            race = _race_id(fighter.get("race_id")) or _race_id(fighter.get("raceId"))
            if race is None:
                continue
            team = _as_int(fighter.get("team_id"))
            if team == 0:
                if race not in attacker:
                    attacker.append(race)
            elif team == 1:
                if race not in defender:
                    defender.append(race)
    hero_ids = []
    element_ids = []
    low, high = HERO_SKILL_RANGE
    element_low, element_high = ELEMENT_SKILL_RANGE
    if isinstance(lineup, dict):
        hero_ids.extend(_skill_ids(lineup.get("hero"), low, high))
        hero_ids.extend(_skill_ids(lineup.get("heroes"), low, high))
        element_ids.extend(_skill_ids(lineup.get("element_skill"), element_low, element_high))
        element_ids.extend(_skill_ids(lineup.get("self_element_skills"), element_low, element_high))
    hero_ids.extend(_skill_ids(sample.get("hero_skill"), low, high))
    element_ids.extend(_skill_ids(sample.get("element_skill"), element_low, element_high))
    if isinstance(formation, dict):
        # 阵型代码解码结果：顶层与逐格都可能带英雄技/元能技（存在才取，不臆造编号）
        for key in HERO_SKILL_KEYS:
            hero_ids.extend(_skill_ids(formation.get(key), low, high, keys=HERO_SKILL_KEYS))
        for key in ELEMENT_SKILL_KEYS:
            element_ids.extend(_skill_ids(formation.get(key), element_low, element_high,
                                          keys=ELEMENT_SKILL_KEYS))
        hero_ids.extend(_skill_ids(formation.get("ps"), low, high, keys=HERO_SKILL_KEYS))
        element_ids.extend(_skill_ids(formation.get("ps"), element_low, element_high,
                                      keys=ELEMENT_SKILL_KEYS))
    if isinstance(defender_data, dict):
        hero_ids.extend(_skill_ids(defender_data.get("hero_skill"), low, high))
        element_ids.extend(_skill_ids(defender_data.get("element_skill"), element_low, element_high))
    if isinstance(cf, dict):
        # 真实排位/竞技场守阵消息：英雄技在 cf.hs，元能技（元素技）在 cf.tsd
        for key in HERO_SKILL_KEYS:
            hero_ids.extend(_skill_ids(cf.get(key), low, high, keys=HERO_SKILL_KEYS))
        for key in ELEMENT_SKILL_KEYS:
            element_ids.extend(_skill_ids(cf.get(key), element_low, element_high, keys=ELEMENT_SKILL_KEYS))
        hero_ids.extend(_skill_ids(cf.get("ps"), low, high, keys=HERO_SKILL_KEYS))
        element_ids.extend(_skill_ids(cf.get("ps"), element_low, element_high, keys=ELEMENT_SKILL_KEYS))
    if records:
        # 对手原始记录里也可能带英雄技/元能技（只认显式技能键，避免把实例 id 误当技能号）
        hero_ids.extend(_skill_ids(records, low, high, keys=HERO_SKILL_KEYS))
        element_ids.extend(_skill_ids(records, element_low, element_high, keys=ELEMENT_SKILL_KEYS))
    defense_buff = None
    if isinstance(defender_data, dict):
        # 原始样本可能只写 bi（归一由 _normalize_defender_aliases 负责，这里兜底）
        defense_buff = _as_int(defender_data.get("defense_buff"))
        if defense_buff is None:
            defense_buff = _as_int(defender_data.get("bi"))
    if defense_buff is None and isinstance(sample, dict):
        defense_buff = _as_int(sample.get("bi"))
    return {"attacker": _dedupe(attacker), "defender": _dedupe(defender),
            "hero_ids": _dedupe(hero_ids), "element_ids": _dedupe(element_ids),
            "defense_buff": defense_buff}


#: 已建模的排位防御之力 id → 官方名称。
#: 2026-11-27 换季：本赛季是 22 战意强化、24 强敌限制、26 繁花成阵；25 多职协同已退场，
#: 但处理器本体仍保留在 scene_paiwei 里供历史回放使用 ⇒ 历史样本里的 bi=25 依然算「已建模」，
#: 不能记进待验证清单（否则会把已经验证过的机制误报成缺口）。
_MODELED_DEFENSE_BUFFS = {22: "战意强化", 24: "强敌限制", 25: "多职协同", 26: "繁花成阵"}


def _defense_buff_status(buff_id):
    """防御之力的验证状态：已建模的 id 按「实战验证」，其余按「待验证」。"""
    return "实战验证" if buff_id in _MODELED_DEFENSE_BUFFS else "待验证"


def _defense_buff_name(buff_id):
    """已建模防御之力的官方名称；其余 id 标「未建模的防御之力」（编号由表格的 ID 列给出）。"""
    return _MODELED_DEFENSE_BUFFS.get(buff_id, "未建模的防御之力")


def _pending_entries(sample, index):
    """该样本里标为「待验证」的精灵插件 / 英雄技 / 元能技 + 防御之力 → 条目列表。"""
    units = battle_units(sample)
    entries = []
    for race in units["attacker"] + units["defender"]:
        for plugin in (index.get("spirits") or {}).get(race, []):
            entries.append({"kind": "精灵插件", "id": plugin["id"], "name": plugin["name"],
                            "status": plugin["status"], "key": "%s|%d" % (plugin["id"], race)})
    for skill_id in units["hero_ids"]:
        plugin = (index.get("heroes") or {}).get(skill_id)
        if plugin is not None:
            entries.append({"kind": "英雄技", "id": plugin["id"], "name": plugin["name"],
                            "status": plugin["status"], "key": plugin["id"]})
    for skill_id in units["element_ids"]:
        plugin = (index.get("elements") or {}).get(skill_id)
        if plugin is not None:
            entries.append({"kind": "元能技", "id": plugin["id"], "name": plugin["name"],
                            "status": plugin["status"], "key": plugin["id"]})
    buff = units["defense_buff"]
    if buff is not None:
        entries.append({"kind": "防御之力", "id": buff, "name": _defense_buff_name(buff),
                        "status": _defense_buff_status(buff), "key": "防御之力|%d" % buff})
    # 同一场里同一精灵可能同时出现在我方与敌方（镜像内战）：按 key 去重，
    # 让「频次」= 出现该条目的错判场数，而不是同一场的重复条数。
    unique, seen = [], set()
    for entry in entries:
        if entry["key"] in seen:
            continue
        seen.add(entry["key"])
        unique.append(entry)
    return [entry for entry in unique if entry.get("status") in PENDING_STATUSES]


def _aggregate_pending(cases):
    """把逐场的待验证条目按 (kind, id) 聚合、按频次降序。"""
    counts = {}
    for case in cases:
        for entry in case.get("pending") or []:
            key = (entry["kind"], str(entry["id"]))
            bucket = counts.get(key)
            if bucket is None:
                bucket = {"kind": entry["kind"], "id": entry["id"], "name": entry["name"],
                          "status": entry["status"], "count": 0, "samples": []}
                counts[key] = bucket
            bucket["count"] += 1
            if case["sample_id"] not in bucket["samples"]:
                bucket["samples"].append(case["sample_id"])
    items = list(counts.values())
    items.sort(key=lambda item: (-item["count"], item["kind"], str(item["id"])))
    return items


def _status_counts(plugins):
    """插件库的状态分布（只读统计，用于证明诊断没有改动状态）。"""
    counts = {}
    for plugin in (plugins or {}).values():
        status = _plugin_status(plugin)
        if isinstance(status, str):
            counts[status] = counts.get(status, 0) + 1
    return counts


def load_plugins(path=None):
    """只读加载插件目录 → (plugins, warnings)；目录缺失/加载失败都降级为空表。"""
    warnings = []
    if path is None:
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins")
    if not os.path.isdir(str(path)):
        return {}, ["插件目录不存在，待验证清单只按样本内容给出：%s" % path]
    try:
        from .plugins import load_dir
        return load_dir(str(path)), warnings
    except Exception as e:
        warnings.append("插件库加载失败（%s），待验证清单降级：%s" % (path, e))
        return {}, warnings


# ---------------------------------------------------------------- 错判归因
def _try_probability(value):
    """容错取概率（失败返回 (None, None)）。"""
    try:
        prob, _extra = _probability_of(value)
        return prob, None
    except ValueError:
        return None, None


DEFENDER_INSPECTION_NAME = "battle-inspection.json"


def _record_key_of_sample(sample):
    """样本 → 实采记录键（`record_key` 优先，其次从 `real_battle_path` / `source_record` 推断）。

    `sync-calibration` 写出的样本带的是**绝对路径** `real_battle_path`，指向
    `<bench>/battles/<record_key>/battle-inspection.json`；路径在别的机器/别的检出上会失效，
    所以这里再兜一层：从路径最后两级倒推 `record_key`。拿不到返回 None（绝不猜）。
    """
    for key in ("record_key", "source_record"):
        value = sample.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    path = sample.get("real_battle_path")
    if not isinstance(path, str) or not path.strip():
        return None
    normalized = os.path.normpath(path)
    parent = os.path.basename(os.path.dirname(normalized))
    leaf = os.path.basename(normalized)
    # <bench>/battles/<record_key>/battle-inspection.json → record_key
    if leaf == DEFENDER_INSPECTION_NAME and parent:
        return parent
    return None


def _benchmark_dirs(sample, bench_dirs=None):
    """候选基准目录：显式参数优先，其次 `sample` 自带的目录，最后仓库默认 data/pvp_benchmarks。"""
    out = []
    for path in list(bench_dirs or ()):
        if path:
            out.append(str(path))
    own = sample.get("benchmark_dir") if isinstance(sample, dict) else None
    if isinstance(own, str) and own.strip():
        out.append(own.strip())
    default_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "data", "pvp_benchmarks")
    out.append(default_dir)
    seen, unique = set(), []
    for path in out:
        full = os.path.abspath(path)
        if full not in seen:
            seen.add(full)
            unique.append(full)
    return unique


def _inspection_from_benchmark(sample, notes, bench_dirs=None):
    """按 `record_key` 只读回查 `<bench>/battles/<record_key>/battle-inspection.json`。

    Wave 11C Stage 4.3：32 场真实 PVP 冒烟里 3 场错判全部显示 `no_battle_log`，而战报其实就在
    本地 `data/pvp_benchmarks/battles/<record_key>/`。根因是样本只带 `real_battle_path`
    （换机器/换检出就失效）或压根没内联 `real_battle`，`diagnose` 便无从对齐两端。

    **严格只读**：只 `open` 读，绝不写 `data/` 下任何文件；读到的内容走内存回填。
    `bench_dirs` 为 None 时按 `_benchmark_dirs` 的顺序找，找到第一份带 `actions` 的就用。
    """
    record_key = _record_key_of_sample(sample)
    if not record_key:
        return None
    for root in _benchmark_dirs(sample, bench_dirs):
        path = os.path.join(root, "battles", record_key, DEFENDER_INSPECTION_NAME)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8-sig") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as e:
            notes.append("回查 %s 失败：%s" % (path, e))
            continue
        if isinstance(data, dict) and _actions_of(data):
            notes.append("按 record_key %s 回查本地战报：%s" % (record_key, path))
            return data
        notes.append("回查到的 %s 里没有 actions 列表" % path)
    return None


def _resolve_real_battle(sample, notes, bench_dirs=None):
    """样本的真实战报：内嵌 real_battle > real_battle_path > 按 record_key 只读回查基准目录。"""
    real = sample.get("real_battle")
    if isinstance(real, dict) and _actions_of(real):
        return real
    path = sample.get("real_battle_path")
    if path:
        try:
            with open(str(path), encoding="utf-8-sig") as stream:
                data = json.load(stream)
        except (OSError, ValueError) as e:
            notes.append("real_battle_path 读取失败：%s" % e)
            data = None
        if isinstance(data, dict) and _actions_of(data):
            return data
        if data is not None:
            notes.append("real_battle_path 读到的文件里没有 actions 列表")
    elif real is not None:
        notes.append("real_battle 没有 actions 列表")
    # 前两条都不行（含「路径失效」）：按 record_key 只读回查本地基准目录
    found = _inspection_from_benchmark(sample, notes, bench_dirs)
    if found is not None:
        return found
    return None


def _resolve_sim_battle(sample):
    """样本的模拟战报：sim_prediction.sim_battle（log 或 battles）。"""
    prediction = sample.get("sim_prediction")
    if not isinstance(prediction, dict):
        return None
    sim = prediction.get("sim_battle")
    if isinstance(sim, dict) and _log_of(sim):
        return sim
    if isinstance(sim, list) and sim:
        return sim
    return None


def _sample_diff(sample, real_battle, sim_battle):
    """降级摘要：样本级差异（没有战报事件流时用）。"""
    real = sample.get("real_battle")
    prediction = sample.get("sim_prediction") or {}
    notes = []
    if real_battle is None:
        notes.append("没有可用的真实战报事件流（real_battle / real_battle_path）")
    if sim_battle is None:
        notes.append("没有可用的模拟战报事件流（sim_prediction.sim_battle）")
    return {
        "has_real_battle": real_battle is not None,
        "has_sim_battle": sim_battle is not None,
        "real_actions": len(_actions_of(real)) if isinstance(real, dict) else 0,
        "sim_events": len(_log_of(sim_battle)) if sim_battle is not None else 0,
        "predicted_win_prob": prediction.get("predicted_win_prob") if isinstance(prediction, dict) else None,
        "wins": prediction.get("wins") if isinstance(prediction, dict) else None,
        "total": prediction.get("total") if isinstance(prediction, dict) else None,
        "notes": notes,
    }


def _real_team_speeds(battle):
    """真实战报 → {队伍号: 全队速度 sp}（顶层或 battles[0] 的 team_speeds，两处都兼容）。"""
    if not isinstance(battle, dict):
        return {}
    rows = battle.get("team_speeds")
    if not isinstance(rows, list):
        rows = []
        for item in battle.get("battles") or []:
            if isinstance(item, dict) and isinstance(item.get("team_speeds"), list):
                rows = item["team_speeds"]
                break
    out = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        team, speed = _as_int(row.get("team_id")), _as_int(row.get("sp"))
        if team in (0, 1) and speed is not None:
            out[team] = speed
    return out


def _normalized_unit_reconciliation(real_battle, sim_units, base_of=None):
    """真实 vs 模拟开战单位按 (team, base_race_id, slot) 归一后对账（P2-A1）。

    区分三类，避免把「伴生实例号不同」误报成「真的缺单位」：
    - missing_true：真实战报有、模拟输入里根本没有这个 (阵营, 本体, 格号)；
    - uid_only：双方都有这个角色，只是 uid 不同（克隆/天觉召唤等伴生按背包实例号恢复）；
    - extra_sim：模拟输入有、真实战报没有（多装出来的单位）。
    """
    real, sim = {}, {}
    for fighter in _real_fighters(real_battle):
        flags = fighter.get("identity_flags") or {}
        if flags.get("ias") is True or flags.get("ibs") is True:
            # 克隆体 / 开战后登场（天觉）本来就不在开战输入里：只由引擎开战创建，不算「真缺失」
            continue
        key = _role_key(fighter.get("team_id"), fighter.get("race_id", fighter.get("raceId")),
                        _slot_of_fighter(fighter), base_of)
        if key is None:
            continue
        real.setdefault(key, []).append(_uid_text(fighter.get("team_id"), fighter.get("fighter_id")))
    for unit in sim_units or []:
        if not isinstance(unit, dict):
            continue
        race = unit.get("base_race_id") if _as_int(unit.get("base_race_id")) is not None else unit.get("race_id")
        key = _role_key(unit.get("team"), race, unit.get("slot"), base_of)
        if key is None:
            continue
        sim.setdefault(key, []).append(unit.get("uid"))

    def row(key, **extra):
        item = {"team": key[0], "base_race_id": key[1], "slot": key[2]}
        item.update(extra)
        return item

    missing, uid_only, extra_sim, matched = [], [], [], 0
    for key in sorted(real):
        if key not in sim:
            missing.append(row(key, real_uids=sorted(filter(None, real[key])),
                               reason="真实战报有、模拟输入没有（真缺失）"))
        elif set(filter(None, real[key])) != set(filter(None, sim[key])):
            uid_only.append(row(key, real_uids=sorted(filter(None, real[key])),
                                sim_uids=sorted(filter(None, sim[key])),
                                reason="同一 (阵营,本体,格号) 双方都有，只是伴生 uid 不同"))
        else:
            matched += 1
    for key in sorted(sim):
        if key not in real:
            extra_sim.append(row(key, sim_uids=sorted(filter(None, sim[key])),
                                reason="模拟输入有、真实战报没有（多装）"))
    return {"matched": matched, "real_total": len(real), "sim_total": len(sim),
            "missing_true": missing, "uid_only": uid_only, "extra_sim": extra_sim,
            "note": "按 (team, base_race_id, slot) 归一；uid_only 只是伴生实例号不同，不是缺单位"}


def _speed_check(real_battle, sim_speed):
    """全队速度与先手一致性核对：真实 sp（战报玩家层）vs 引擎判先手时的全队速度。"""
    real = _real_team_speeds(real_battle)
    sim = {}
    first = None
    if isinstance(sim_speed, dict):
        first = _as_int(sim_speed.get("first_team"))
        for key, value in (sim_speed.get("teams") or {}).items():
            total = _as_int((value or {}).get("total"))
            if total is not None:
                sim[_as_int(key)] = total
    sim = dict((key, value) for key, value in sim.items() if key in (0, 1))
    real_first = None
    if 0 in real and 1 in real and real[0] != real[1]:
        real_first = 0 if real[0] > real[1] else 1
    return {"real": dict((str(key), value) for key, value in sorted(real.items())),
            "sim": dict((str(key), value) for key, value in sorted(sim.items())),
            "real_first": real_first, "sim_first": first,
            "match": (real_first == first) if (real_first is not None and first is not None) else None,
            "delta": dict((str(key), sim[key] - real[key]) for key in sorted(real) if key in sim),
            "note": "先手 = 全队速度（sp）高的一方；real 取战报玩家层 sp，sim 取引擎第 1 个大回合判先手口径"}


def _diagnose_input_check(input_check, real_battle, sim_battle, base_of=None):
    """错判场的输入侧诊断块：背包年龄 + 未拥有降级 + 归一单位对账 + 速度/先手核对。"""
    check = dict(input_check) if isinstance(input_check, dict) else {}
    units = sim_battle.get("units") if isinstance(sim_battle, dict) else None
    if real_battle is None:
        check["unit_reconciliation"] = {"skipped": True, "reason": "没有可用的真实战报事件流"}
    else:
        check["unit_reconciliation"] = _normalized_unit_reconciliation(real_battle, units, base_of)
    check["speed_check"] = _speed_check(real_battle, check.get("speed"))
    return check

def diagnose_mispredictions(samples, predictor=None, predictions=None, plugins=None, plugin_dir=None,
                            bench_dirs=None, src=None):
    """错判场自动归因 + 「以战养战」待验证清单。

    - predicted_winner 与 accuracy 同一套规则（平局 = None，按「未判对」计入错判场，
      但在 case 里标 tie=True 并注明没有方向性分叉）；
    - 有真实战报与模拟日志时按 (actor, si) 对齐，定位首个分叉点；
    - 真实战报缺失时按 `record_key` **只读**回查 `<bench>/battles/<record_key>/battle-inspection.json`
      （Wave 11C Stage 4.3：32 场真实 PVP 里 3 场错判此前全部卡在 no_battle_log）；
    - `bench_dirs` 指定回查用的基准目录（省略时依次试样本自带的 `benchmark_dir` 与仓库
      `data/pvp_benchmarks`）；单测用 tmp_path 隔离，不碰真实 data/；
    - 只有静态样本时降级输出样本级差异摘要（degraded = "no_battle_log"）；
    - 传 plugins（dict）或 plugin_dir（路径，默认仓库 plugins/）时，只读提取双方出战精灵、
      英雄技（30xxxx）、元能技（50xxxx）与防御之力 bi 里「待验证」的条目，按在错判场中
      出现的频次降序汇总。不修改任何插件 status。
    - 每个 case 另带 `input_check`（SIM-2）：背包快照比战报早多少天（>2 天告警）、未拥有降级
      记录、按 (team, base_race_id, slot) 归一的单位对账（区分真缺失与伴生 uid 不同）、
      全队速度/先手一致性；没有真实战报时单位对账标 skipped。
    """
    samples = list(samples or [])
    if predictions is None:
        predictions = {}
    if isinstance(plugins, (str, os.PathLike)):
        plugin_dir, plugins = str(plugins), None
    warnings = []
    if plugins is None:
        plugins, plugin_warnings = load_plugins(plugin_dir)
        warnings.extend(plugin_warnings)
    index = plugin_index(plugins)
    status_before = _status_counts(plugins)
    # 伴生 uid 归一的图鉴本体映射（Wave 12-B2）：没传 src 时为空表 ⇒ base 退回原始 race_id
    base_of = base_of_mapping(src)
    cases = []
    tie_cases = 0
    for position, sample in enumerate(samples):
        if not isinstance(sample, dict):
            continue
        sample_id = sample.get("sample_id") or "样本%d" % (position + 1)
        try:
            actual = normalize_winner(sample.get("actual_winner"))
        except ValueError as e:
            warnings.append("%s：actual_winner 不合法，已跳过（%s）" % (sample_id, e))
            continue
        prob = None
        origin = None
        extra = {}
        if isinstance(predictions, dict) and sample_id in predictions:
            prob, _origin = _try_probability(predictions[sample_id])
            origin = "predictions"
        elif predictor is not None:
            try:
                prob, extra = _probability_of(predictor(sample))
                origin = "predictor"
            except Exception as e:
                warnings.append("%s：predictor 失败（%s：%s）" % (sample_id, type(e).__name__, e))
                continue
        if prob is None:
            prob, extra = _sample_prediction(sample)
            origin = "sample"
        if prob is None:
            continue
        try:
            predicted = predicted_winner(prob)
        except ValueError as e:
            warnings.append("%s：预测概率不合法，已跳过（%s）" % (sample_id, e))
            continue
        if predicted == actual:
            continue
        if predicted is None:
            tie_cases += 1
        case = {"sample_id": sample_id, "scene": sample.get("scene"), "actual_winner": actual,
                "actual_text": WINNER_TEXT.get(actual), "predicted_winner": predicted,
                "predicted_text": (WINNER_TEXT.get(predicted) if predicted is not None else "平局（未判对）"),
                "predicted_win_prob": prob, "prediction_origin": origin,
                # 实采记录键：修复单靠它把样本 ID 对回 battles/<record_key>/（没有就如实写 None）
                "record_key": _record_key_of_sample(sample),
                "tie": predicted is None, "notes": []}
        real_battle = _resolve_real_battle(sample, case["notes"], bench_dirs=bench_dirs)
        # 模拟事件流：样本自带优先，其次是**本次实时引擎**刚跑出来的 event log（predictor 返回体里的
        # sim_battle）。此前只读 sample["sim_prediction"]，`diagnose --run-sim` 明明跑了引擎，
        # 却因为 sample 是磁盘上的旧内容而永远拿不到 sim_battle——3 场错判因此被误报成
        # no_battle_log（Wave 11C Stage 4.3）。
        sim_battle = _resolve_sim_battle(sample)
        if sim_battle is None and isinstance(extra, dict):
            sim_battle = _resolve_sim_battle({"sim_prediction": extra})
        if real_battle is None or sim_battle is None:
            case["divergence"] = None
            case["degraded"] = "no_battle_log"
            case["sample_diff"] = _sample_diff(sample, real_battle, sim_battle)
        else:
            # 2026-12-03 Wave12-B2：伴生 uid 归一需要「图鉴本体映射」与「模拟侧开战单位」。
            # 二者都缺失时自动退回原始 race_id 与字面 uid（与旧行为逐字一致）。
            case["divergence"] = first_skill_divergence(real_battle, sim_battle, base_of=base_of)
            case["degraded"] = None
            case["sample_diff"] = None
        case["pending"] = _pending_entries(sample, index)
        case["units"] = battle_units(sample)
        # 输入侧诊断（SIM-2）：背包快照年龄、未拥有降级、归一单位对账、速度/先手一致性。
        # 旧预测器没有 input_check 时照常给后两项（真实战报 + 模拟单位仍在手上），不报错。
        source_check = extra.get("input_check") if isinstance(extra, dict) else None
        case["input_check"] = _diagnose_input_check(source_check, real_battle, sim_battle, base_of)
        age = case["input_check"].get("roster_age_days")
        if age is not None and age > 2:
            case["notes"].append("背包快照比战报早 %.1f 天：快照里没有的精灵按模板 5 降级装配（"
                                  "未拥有降级记录见 input_check.unowned_degraded）" % age)
        if case["tie"]:
            case["notes"].append("预测概率正好 0.5（平局口径：未判对），没有方向性分叉可比")
        cases.append(case)
    status_after = _status_counts(plugins)
    if status_before != status_after:            # 防御性断言：诊断绝不改插件状态
        warnings.append("插件状态在诊断期间发生变化（本不该发生）：%r → %r" % (status_before, status_after))
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now_iso(),
        "total_samples": len(samples),
        "mispredicted": len(cases),
        "tie_cases": tie_cases,
        "cases": cases,
        "pending_ranking": _aggregate_pending(cases),
        "plugin_status": {"before": status_before, "after": status_after,
                          "readonly": status_before == status_after},
        "plugins_loaded": len(plugins or {}),
        "warnings": warnings,
    }


# ---------------------------------------------------------------- 报告
def build_report(evaluation=None, diagnosis=None):
    """把评估与归因结果拼成一份完整报告（JSON 与 Markdown 共用）。"""
    evaluation = evaluation or {}
    diagnosis = diagnosis or {"cases": [], "pending_ranking": [], "warnings": []}
    gate = {"status": evaluation.get("gate_status"),
            "passed": evaluation.get("gate_passed"),
            "wilson_reference_only": evaluation.get("wilson_reference_only"),
            "min_samples": evaluation.get("min_samples"),
            "min_accuracy": evaluation.get("min_accuracy"),
            "caveat": evaluation.get("caveat")}
    warnings = list(evaluation.get("warnings") or []) + list(diagnosis.get("warnings") or [])
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now_iso(),
        "gate": gate,
        "caveat": evaluation.get("caveat"),
        "evaluation": {key: value for key, value in evaluation.items() if key != "rows"},
        "mispredictions": {"total_samples": diagnosis.get("total_samples"),
                           "mispredicted": diagnosis.get("mispredicted"),
                           "tie_cases": diagnosis.get("tie_cases"),
                           "cases": diagnosis.get("cases") or [],
                           "pending_ranking": diagnosis.get("pending_ranking") or [],
                           "plugin_status": diagnosis.get("plugin_status"),
                           "plugins_loaded": diagnosis.get("plugins_loaded")},
        "pending_ranking": diagnosis.get("pending_ranking") or [],
        "warnings": warnings,
        "limits": ["模拟参考，不承诺真实胜率：指标基于模拟预测与真实战报的对照",
                   "样本不足或无真实战报时只能作方向性参考",
                   "错判归因的分叉点只定位到「首个 (actor, si) 不同的一手」，不自动判定根因",
                   "待验证清单只统计标为待验证的插件与防御之力，未注册技能号不进入榜单"],
    }


def render_report_json(report, indent=2):
    """报告 → JSON 文本（ensure_ascii=False，便于直接落盘与人工查看）。"""
    return json.dumps(report, ensure_ascii=False, indent=indent, sort_keys=False, default=str)


def _fmt_number(value, digits=4):
    """数值格式化：None → —；浮点按位数；整数原样。"""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        return ("%." + str(digits) + "f") % value
    return str(value)


def _fmt_rate(value):
    """比率 → 百分数文本；None → —。"""
    if value is None:
        return "—"
    return "%.2f%%" % (float(value) * 100)


def _cell(value):
    """Markdown 表格单元格：列表用「、」连接、字典用 k=v、转义竖线、None 换成 —。"""
    if value is None:
        text = "—"
    elif isinstance(value, (list, tuple)):
        text = "、".join(_cell_text(item) for item in value) if value else "—"
    elif isinstance(value, dict):
        text = "；".join("%s=%s" % (key, _cell_text(item)) for key, item in value.items()) if value else "—"
    else:
        text = _cell_text(value)
    return text.replace("|", "\\|").replace("\n", " ")


def _cell_text(value):
    """单元格里的单个值：浮点按整数优先显示。"""
    if isinstance(value, float):
        return _fmt_number(value)
    if isinstance(value, dict):
        return "；".join("%s=%s" % (key, _cell_text(item)) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return "、".join(_cell_text(item) for item in value)
    return str(value)


def _table(headers, rows):
    """Markdown 表格。"""
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(_cell(item) for item in row) + " |")
    return "\n".join(lines)


def _scene_rows(evaluation):
    """分场景表行。"""
    rows = []
    for scene in SCENES:
        block = (evaluation.get("by_scene") or {}).get(scene) or {}
        rows.append([SCENE_NAMES.get(scene, scene), block.get("evaluated", 0), block.get("correct", 0),
                     block.get("ties", 0), _fmt_rate(block.get("accuracy")),
                     _fmt_number(block.get("brier"))])
    return rows


def _case_rows(diagnosis):
    """错判场逐场分叉表的行。"""
    rows = []
    for case in diagnosis.get("cases") or []:
        divergence = case.get("divergence") or {}
        if not divergence.get("found"):
            fork = "无分叉"
        else:
            real = divergence.get("real") or {}
            sim = divergence.get("sim") or {}
            if divergence.get("diverged_field") == "actor":
                fork = "第 %s 条：行动者 %s → %s（真实技能 #%s）" % (
                    divergence.get("index"), real.get("actor"), sim.get("actor"),
                    real.get("si") if real.get("si") is not None else "—")
            else:
                fork = "第 %s 条：真实 #%s → 模拟 #%s（行动者 %s）" % (
                    divergence.get("index"),
                    real.get("si") if real.get("si") is not None else "—",
                    sim.get("si") if sim.get("si") is not None else "—",
                    divergence.get("actor"))
        rows.append([case.get("sample_id"), SCENE_NAMES.get(case.get("scene"), case.get("scene") or "—"),
                     case.get("actual_text") or case.get("actual_winner"),
                     case.get("predicted_text") or _fmt_number(case.get("predicted_winner")),
                     _fmt_number(case.get("predicted_win_prob")),
                     fork,
                     "无战报（降级）" if case.get("degraded") == "no_battle_log" else "有战报"])
    return rows


def render_report_markdown(report):
    """报告 → 中文 Markdown（含口径门禁横幅、分场景表、错判场分叉表、待验证榜单）。"""
    report = report or {}
    gate = report.get("gate") or {}
    evaluation = report.get("evaluation") or {}
    diagnosis = report.get("mispredictions") or {}
    lines = []
    lines.append("# 真实 PVP 校准报告")
    lines.append("")
    lines.append("生成时间：%s　　样本库版本：schema %s" % (report.get("generated_at") or "—",
                                                       report.get("schema_version")))
    lines.append("")
    lines.append("## 口径门禁")
    lines.append("")
    if gate.get("passed"):
        lines.append("> ✅ **口径门禁：已通过 —— %s**" % (gate.get("status") or "calibrated"))
        lines.append("> %s" % (gate.get("caveat") or "已通过当前校准门禁"))
    else:
        lines.append("> ⚠️ **口径门禁：未通过 —— %s**" % (gate.get("status") or "insufficient_samples"))
        lines.append("> %s" % (gate.get("caveat") or "模拟参考，不承诺真实胜率"))
    lines.append("> 门槛：已评估 ≥ %s 场且判对率 ≥ %s" % (
        _fmt_number(gate.get("min_samples")),
        _fmt_rate(gate.get("min_accuracy"))))
    lines.append("> Wilson 区间参考性：%s" % ("只作参考" if gate.get("wilson_reference_only") else "可作参考"))
    lines.append("")
    lines.append("## 总览")
    lines.append("")
    lines.append(_table(
        ["指标", "数值"],
        [["样本总数", evaluation.get("total_samples")],
         ["已评估", evaluation.get("evaluated")],
         ["判对", evaluation.get("correct")],
         ["判错", evaluation.get("wrong")],
         ["平局（未判对）", evaluation.get("ties")],
         ["判对率", _fmt_rate(evaluation.get("accuracy"))],
         ["Brier 分数", _fmt_number(evaluation.get("brier_score"))],
         ["Wilson 95% 区间", "%s ~ %s" % (_fmt_rate(evaluation.get("wilson_low")),
                                          _fmt_rate(evaluation.get("wilson_high")))],
         ["Top-3 命中率", "%s（%s / %s）" % (_fmt_rate(evaluation.get("top3_hit_rate")),
                                            _fmt_number(evaluation.get("top3_hits")),
                                            _fmt_number(evaluation.get("top3_evaluated")))]]))
    lines.append("")
    lines.append("## 分场景")
    lines.append("")
    lines.append(_table(["场景", "已评估", "判对", "平局", "判对率", "Brier"], _scene_rows(evaluation)))
    lines.append("")
    lines.append("## 校准分桶（预测胜率 vs 实际胜率）")
    lines.append("")
    buckets = evaluation.get("calibration_buckets") or []
    if buckets:
        lines.append(_table(
            ["分桶", "场次", "平均预测", "实际胜率", "偏差（实际−预测）"],
            [[item.get("label"), item.get("count"), _fmt_rate(item.get("mean_prob")),
              _fmt_rate(item.get("actual_rate")),
              ("%+.2fpp" % (float(item.get("gap")) * 100.0)
               if isinstance(item.get("gap"), (int, float)) else "—")]
             for item in buckets]))
        lines.append("")
        lines.append("加权 ECE（Expected Calibration Error）：%s　　种子数：%s"
                     % (_fmt_number(evaluation.get("ece")),
                        _fmt_number(evaluation.get("seed_count"))))
        if evaluation.get("attacker_psychic_inferred"):
            lines.append("")
            lines.append("> ⚠️ 攻方通灵技为**推定值**（战报缺 `sc.p`）：%s 场。同一场对局的"
                         "「校准链路」与「求解器链路」可能用了不同通灵技。"
                         % _fmt_number(evaluation.get("attacker_psychic_inferred_count")))
    else:
        lines.append("没有可用的预测样本，无法分桶。")
    lines.append("")
    sensitivity = evaluation.get("affix_sensitivity") or {}
    if sensitivity.get("enabled"):
        lines.append("## 攻方阵型加成敏感性（a=0 基线 vs a=3 / a=6）")
        lines.append("")
        lines.append("> %s" % (sensitivity.get("note") or ""))
        lines.append("")
        _baseline = sensitivity.get("baseline") or {}
        _rows = [["a=0（基线）", _baseline.get("evaluated", 0),
                  _fmt_rate(_baseline.get("mean_win_rate")), "—", "—"]]
        for value in sensitivity.get("values") or ():
            item = (sensitivity.get("by_value") or {}).get(str(value)) or {}
            delta = item.get("delta_win_rate")
            _rows.append(["a=%s" % value, item.get("evaluated", 0),
                          _fmt_rate(item.get("mean_win_rate")),
                          ("%+.2fpp" % (float(delta) * 100.0)
                           if isinstance(delta, (int, float)) else "—"),
                          item.get("flip_count", 0)])
        lines.append(_table(["档位", "已评估", "我方预测胜率均值", "Δ 胜率", "胜负翻转场次"], _rows))
        lines.append("")
        flips = []
        for value in sensitivity.get("values") or ():
            item = (sensitivity.get("by_value") or {}).get(str(value)) or {}
            for flip in item.get("flips") or []:
                flips.append(["a=%s" % value, flip.get("sample_id"),
                              WINNER_TEXT.get(flip.get("baseline_winner"), "平局"),
                              WINNER_TEXT.get(flip.get("value_winner"), "平局"),
                              _fmt_rate(flip.get("baseline_prob")),
                              _fmt_rate(flip.get("value_prob"))])
        if flips:
            lines.append("胜负翻转场次：")
            lines.append("")
            lines.append(_table(["档位", "样本", "a=0 判", "该档判", "a=0 概率", "该档概率"], flips))
        else:
            lines.append("没有样本因档位改变而翻转胜负。")
        errors = []
        for value in sensitivity.get("values") or ():
            item = (sensitivity.get("by_value") or {}).get(str(value)) or {}
            for sample_id, message in (item.get("errors") or {}).items():
                errors.append(["a=%s" % value, sample_id, message])
        if errors:
            lines.append("")
            lines.append(_table(["档位", "样本", "失败原因"], errors))
        lines.append("")
    lines.append("## 错判场归因")
    lines.append("")
    cases = diagnosis.get("cases") or []
    if not cases:
        lines.append("无错判场（或没有可评估的预测值）。")
    else:
        lines.append("共 %d 场错判（其中平局 %s 场）。" % (len(cases), _fmt_number(diagnosis.get("tie_cases"))))
        lines.append("")
        lines.append(_table(["样本", "场景", "实战", "预测", "概率", "首个分叉（下标：真实 → 模拟）", "战报"],
                            _case_rows(diagnosis)))
        lines.append("")
        lines.append("### 逐场分叉字段")
        lines.append("")
        for case in cases[:20]:
            divergence = case.get("divergence") or {}
            lines.append("**%s**（实战 %s / 预测 %s）" % (
                case.get("sample_id"), case.get("actual_text") or case.get("actual_winner"),
                case.get("predicted_text") or case.get("predicted_winner")))
            if divergence.get("found"):
                lines.append("")
                lines.append("首个分叉：第 %s 条，行动者 %s，%s。" % (
                    divergence.get("index"), divergence.get("actor"),
                    "技能号不同" if divergence.get("diverged_field") == "si"
                    else ("行动者不同" if divergence.get("diverged_field") == "actor" else "两侧条数不同")))
                lines.append("")
                rows = []
                for field in divergence.get("fields") or []:
                    real = field.get("real")
                    sim = field.get("sim")
                    rows.append([field.get("field"),
                                 real if isinstance(real, (list, dict)) else _fmt_number(real),
                                 sim if isinstance(sim, (list, dict)) else _fmt_number(sim),
                                 field.get("note") or ""])
                lines.append(_table(["字段", "真实战报", "模拟", "备注"], rows))
            else:
                lines.append("")
                lines.append("未定位到分叉：%s（降级：%s）。" % (
                    divergence.get("reason") or "无战报事件流",
                    case.get("degraded") or "—"))
                for note in (case.get("sample_diff") or {}).get("notes") or []:
                    lines.append("- %s" % note)
            lines.append("")
    lines.append("## 待验证条目排行")
    lines.append("")
    ranking = report.get("pending_ranking") or diagnosis.get("pending_ranking") or []
    if not ranking:
        lines.append("没有待验证条目（插件库缺失或错判场里没有待验证项）。")
    else:
        lines.append("按在错判场中出现的频次降序：")
        lines.append("")
        lines.append(_table(["类型", "编号/ID", "名称", "状态", "出现次数", "涉及样本"],
                            [[item.get("kind"), item.get("id"), item.get("name"), item.get("status"),
                              item.get("count"), "、".join(item.get("samples") or [])] for item in ranking]))
    lines.append("")
    warnings = report.get("warnings") or []
    if warnings:
        lines.append("## 警告")
        lines.append("")
        for warning in warnings:
            lines.append("- %s" % warning)
        lines.append("")
    lines.append("## 已知限制")
    lines.append("")
    for limit in report.get("limits") or []:
        lines.append("- %s" % limit)
    lines.append("")
    return "\n".join(lines)
