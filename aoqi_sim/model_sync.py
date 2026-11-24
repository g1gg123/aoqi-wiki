# -*- coding: utf-8 -*-
"""档位 A「新精灵启动自动检测与一键自动建模」的**纯函数与状态层**。

对标 `aoqi_sim/avatar_sync.py`：不联网、不起进程、不 import `tools/`，时钟 / 判活 / 读写
一律可注入，测试全用临时目录与假函数。

分工（规格：`docs/superpowers/specs/2026-11-24-新精灵自动建模-design.md`）：

- `tools/model/run_job.py`（后台任务）用本模块算「缺哪些建模项」「写面有没有越界」「怎么回滚」；
- `aoqi_sim/model_jobs.py`（网页侧）复用任务目录、报告读取与 dsh 可用性判定；
- `aoqi_sim/webserver.py` 只在 `/api/model/*` 里转手，不直接改插件。

三块纯函数：

1. `classify_gaps`：把 `lingchu_status` 的建模状态 + 图鉴技能原文，分成
   **可自动建模**（未建模子句 / 未建模词条 / 英雄技缺口）与**只能人工**（元素技登记、
   通灵技规则、龙尊 Almighty 专属技能）两类，一个缺口都不丢；
2. `snapshot_tree` / `audit_changes` / `rollback_plugins`：dsh 跑之前拍快照、跑完审写面、
   越界就精确回滚（plugins/ 与源码都进备份，源码只允许「没被动过」）；
3. 跨进程单飞锁与原子 JSON 读写。

退出码（写进 `tools/model/run_job.py` 的 `--help` 与模块文档，网页按它显示中文原因）：

| 码 | 含义 | 插件目录 |
|---|---|---|
| 0 | 完成（没有缺口也算完成） | 保留（有变更时是新插件） |
| 1 | 未预期异常 | 有变更则回滚 |
| 2 | 前置条件不满足（没有 dsh 脚本、没有官方资源） | 不动 |
| 3 | 写面越界（已回滚） | 回滚 |
| 4 | 已有任务在跑（抢不到单飞锁） | 不动 |
| 5 | 官方资源不可用（联网与缓存都失败） | 不动 |
| 6 | 门禁校验不通过（已回滚） | 回滚 |
| 7 | dsh 执行失败或超时（有残余修改也回滚） | 回滚 |
"""
import hashlib
import json
import os
import re
import shutil
import time

from . import webjobs

#: 报告 / 状态里出现的就是这个 schema 字符串
SCHEMA = "aoqi/model-sync/1"
#: 任务种类（`webjobs` 的状态文件与网页的任务表都按这个认）
KIND = "model"
#: 单飞锁文件名（放在任务目录里，跨进程互斥）
LOCK_NAME = "sync.lock"
#: 扫描状态（race_id 全集 + 上一次缺口分类），`build` 靠它挑目标
SCAN_STATE_NAME = "scan-state.json"
#: 最近一次扫描报告（网页状态接口读它）
LATEST_SCAN_NAME = "latest-scan.json"
#: 最近一次建模报告（网页状态接口读它）
LATEST_BUILD_NAME = "latest-build.json"
#: 报告文件后缀（`<job-id>.report.json`，与状态文件 `<job-id>.json` 区分开）
REPORT_SUFFIX = ".report.json"
#: dsh 只允许往这三个子目录写插件（`plugins/spirits/` 根目录也不行，必须落在品质子目录）
AUTO_PLUGIN_SUBDIRS = ("entries", "spirits", "hero")
#: 人工确认过的插件状态：绝不允许被自动建模改动
PROTECTED_STATUSES = frozenset(("文档确认", "实战验证"))
#: 自动生成的插件必须挂这个状态（等真人核对）
PENDING_STATUS = "待验证"
#: 写面审计要盯的源码目录（相对程序目录）
CODE_WATCH_DIRS = ("aoqi_sim", "aoqi_client", "web", "tools", "tests")
#: 参与写面审计的源码后缀：二进制资产（web/assets 下的 PNG、SWF）体积大又不该手改，
#: 不逐个算 sha256（规格要求「任何非 plugins/ 文件变动直接违规」，文本类足够覆盖真实风险）
CODE_SUFFIXES = frozenset((".py", ".js", ".mjs", ".css", ".html", ".json", ".md", ".txt",
                           ".cmd", ".ps1", ".bat", ".yml", ".yaml", ".toml", ".ini", ".cfg"))
#: 跳过目录（编译缓存）与文件后缀
SKIP_DIRS = frozenset(("__pycache__", ".pytest_cache", ".git", "node_modules"))
SKIP_SUFFIXES = frozenset((".pyc", ".pyo"))
#: 由 `inputs.py` 专用函数建模的英雄技（不走 `plugins/hero/` 插件，也不算缺口）。
#: 与 `heroes.BUILTIN_HERO_SKILLS` 必须一致（测试里有断言守着）。
BUILTIN_HERO_SKILL_IDS = frozenset((306486, 306643, 307266))
#: 英雄技原文里「技能效果」段的标记（与 `heroes.hero_effect_text` 同一口径）
_HERO_EFFECT = re.compile(r"技能效果：")
#: `plugins/spirits/<品质>/<raceId>-<名字>.json` 的文件名口径
_SPIRIT_FILE = re.compile(r"^\d+-.+\.json$")

EXIT_OK = 0
EXIT_UNEXPECTED = 1
EXIT_PRECONDITION = 2
EXIT_SCOPE_VIOLATION = 3
EXIT_LOCKED = 4
EXIT_RESOURCES = 5
EXIT_GATE_FAILED = 6
EXIT_DSH_FAILED = 7

EXIT_TEXT = {
    EXIT_OK: "完成",
    EXIT_UNEXPECTED: "未预期异常",
    EXIT_PRECONDITION: "前置条件不满足",
    EXIT_SCOPE_VIOLATION: "写面越界（已回滚）",
    EXIT_LOCKED: "已有任务在跑",
    EXIT_RESOURCES: "官方资源不可用",
    EXIT_GATE_FAILED: "门禁校验不通过（已回滚）",
    EXIT_DSH_FAILED: "dsh 执行失败或超时",
}


# ------------------------------------------------------------------ 基础小工具


def valid_job_id(job_id):
    """任务 id 只允许 `[0-9A-Za-z_-]`（防目录穿越；结尾用 `\\Z` 不吃换行）。"""
    return bool(webjobs.JOB_ID_RE.match(str(job_id or "")))


def int_or_none(value):
    """任意值 → int；bool / None / 解析不了返回 None（别把 True 当成 1）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text)
    return None


def float_or_none(value):
    """任意值 → float；解析不了（含 bool/None）返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def int_list(values):
    """任意可迭代 → 去重排序的整数列表（跳过解析不了的项）。"""
    out = set()
    for value in values or ():
        number = int_or_none(value)
        if number is not None:
            out.add(number)
    return sorted(out)


def iso_text(moment):
    """时间戳 → 本地 ISO 字符串（网页直接显示；转不了原样返回）。"""
    if moment in (None, ""):
        return None
    value = float_or_none(moment)
    if value is None:
        return str(moment)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(value))


# ------------------------------------------------------------------ 路径


def lock_path(job_dir):
    return os.path.join(job_dir, LOCK_NAME)


def state_path(job_dir, job_id):
    if not valid_job_id(job_id):
        raise ValueError("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id)
    return os.path.join(job_dir, str(job_id) + ".json")


def report_name(job_id):
    if not valid_job_id(job_id):
        raise ValueError("任务 id 不合法（只允许数字、字母、下划线和连字符）：%s" % job_id)
    return str(job_id) + REPORT_SUFFIX


def report_path(job_dir, job_id=None, kind="scan"):
    """报告路径：给 `job_id` 就是 `<id>.report.json`，否则是 `latest-<kind>.json`。"""
    if job_id not in (None, ""):
        return os.path.join(job_dir, report_name(job_id))
    return os.path.join(job_dir, LATEST_SCAN_NAME if kind == "scan" else LATEST_BUILD_NAME)


def scan_state_path(job_dir):
    return os.path.join(job_dir, SCAN_STATE_NAME)


def latest_scan_path(job_dir):
    return os.path.join(job_dir, LATEST_SCAN_NAME)


def latest_build_path(job_dir):
    return os.path.join(job_dir, LATEST_BUILD_NAME)


# ------------------------------------------------------------------ 原子读写


def read_json(path, default=None, opener=None):
    """读 JSON；读不了 / 不是 JSON 时返回 `default`（不抛）。"""
    open_fn = opener or open
    try:
        with open_fn(path, "r", encoding="utf-8-sig") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def write_json_atomic(path, data, replace=None):
    """原子写 JSON：先写同目录临时文件，再 `os.replace`（不留半个文件）。"""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=1)
    temp = "%s.tmp-%d" % (path, os.getpid())
    try:
        with open(temp, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        (replace or os.replace)(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise
    return path


# ------------------------------------------------------------------ 跨进程单飞锁


def _read_lock(path):
    data = read_json(path)
    return data if isinstance(data, dict) else None


def acquire_lock(job_dir, pid=None, alive_fn=None, now=None, opener=None):
    """抢单飞锁（跨进程）：返回 `{held, took_over, holder, reason, error}`。

    - 用 `O_CREAT | O_EXCL` 建 `<job-dir>/sync.lock`，建成即持有；
    - 已存在：读里面的 pid，活着 → `held=False` 并给中文原因（调用方退出 4）；
      死了 / 读不了 → 接管（覆盖写）并记「接管上次残留的锁」；
    - 建锁本身失败（磁盘/权限）→ `held=False, error=True`（这不是「有人在跑」，别报成 4）；
    - `alive_fn` 可注入（测试里不需要真进程）。
    """
    os.makedirs(job_dir, exist_ok=True)
    path = lock_path(job_dir)
    mine = os.getpid() if pid is None else int(pid)
    moment = time.time() if now is None else float(now)
    alive = alive_fn or webjobs.pid_alive
    payload = {"pid": mine, "kind": KIND, "started": moment}
    text = json.dumps(payload, ensure_ascii=False)
    open_fn = opener or os.open
    try:
        handle = open_fn(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        holder = _read_lock(path)
        holder_pid = (holder or {}).get("pid")
        try:
            holder_alive = bool(holder_pid) and bool(alive(holder_pid))
        except Exception:                              # noqa: BLE001 - 判活失败按「不活」处理
            holder_alive = False
        if holder_alive:
            return {"held": False, "took_over": False, "holder": holder or {}, "error": False,
                    "reason": "已有精灵建模任务在跑（pid %s）" % holder_pid}
        write_json_atomic(path, payload)
        return {"held": True, "took_over": True, "holder": holder or {}, "error": False,
                "reason": "接管上次残留的锁（pid %s 已不在）" % (holder_pid or "未知")}
    except OSError as exc:
        return {"held": False, "took_over": False, "holder": None, "error": True,
                "reason": "建锁失败（%s）：%s" % (path, exc)}
    try:
        os.write(handle, text.encode("utf-8"))
    finally:
        os.close(handle)
    return {"held": True, "took_over": False, "holder": payload, "error": False, "reason": None}


def release_lock(lock_file, pid=None, unlink=None):
    """释放锁：**只在锁里的 pid 是自己时**删除（别删别人的锁）；返回是否真的删了。"""
    mine = os.getpid() if pid is None else int(pid)
    if not os.path.isfile(lock_file):
        return False
    holder = _read_lock(lock_file)
    if not holder or int_or_none(holder.get("pid")) != mine:
        return False
    try:
        (unlink or os.unlink)(lock_file)
    except OSError:
        return False
    return True


# ------------------------------------------------------------------ 缺口分类


def _spirit_index(lingchu):
    """图鉴导出 → {race_id(int): 记录}。"""
    index = {}
    for spirit in (lingchu or {}).get("spirits") or []:
        if not isinstance(spirit, dict):
            continue
        race = int_or_none(spirit.get("race_id"))
        if race is not None:
            index[race] = spirit
    return index


def _skill_of(spirit, category):
    for skill in (spirit or {}).get("skills") or []:
        if isinstance(skill, dict) and skill.get("category") == category:
            return skill
    return None


def _skill_desc(skill):
    return (skill or {}).get("desc") or ""


def hero_effect_text(desc):
    """英雄技原文 → 「技能效果」段正文；没有该段（只加属性的简单英雄技）返回 None。

    与 `aoqi_sim/heroes.py` 的 `hero_effect_text` 同一口径（同一正则）；本模块不 import heroes。
    """
    text = desc or ""
    match = _HERO_EFFECT.search(text)
    if match is None:
        return None
    body = re.sub(r"<[^>]*>", "", text[match.end():]).strip()
    return body or None


def hero_gaps_of(spirit, hero_plugins=None):
    """一只精灵的英雄技缺口：有「技能效果」段、又没登记进 `plugins/hero/`，才是缺口。

    只有属性效果的简单英雄技（没有「技能效果：」）由 `inputs.py` 的通用属性加成处理，
    不算缺口；三个由专用函数建模的英雄技（`BUILTIN_HERO_SKILL_IDS`）也不算缺口。
    """
    skill = _skill_of(spirit, "英雄技")
    if skill is None:
        return []
    skill_id = int_or_none(skill.get("skill_id"))
    if skill_id is None or skill_id in BUILTIN_HERO_SKILL_IDS:
        return []
    effect = hero_effect_text(_skill_desc(skill))
    if not effect:
        return []
    if skill_id in dict(hero_plugins or {}):
        return []
    return [{"skill_id": skill_id, "name": skill.get("name") or "", "desc": effect}]


def self_element_skill_ids(src=None):
    """官方 `TransformSkillConfig` 里类型 2（幻元技）的技能号集合。

    `src` 不可用（没有官方资源）时返回空集——调用方还有「技能名以幻元技结尾」的兜底判定，
    不会把幻元技误报成需要人工登记的元素技。
    """
    try:
        from .transform import self_element_skill_ids as _ids

        return set(_ids(src or {}))
    except Exception:                                        # noqa: BLE001 - 可选表，失败降级
        return set()


def _is_self_element_skill(skill, skill_id, self_ids):
    """幻元技判定：官方类型 2 标注优先，其次按技能名「…幻元技」兜底（无 SWF 时也成立）。"""
    if skill_id is not None and skill_id in set(int_list(self_ids)):
        return True
    return str((skill or {}).get("name") or "").endswith("幻元技")


def element_gaps_of(spirit, element_skill_ids=(), empowerment_skill_ids=(),
                    self_element_skill_ids=()):
    """元素技缺口：既不在通用元素技表、也不在专用插件/赋能技集合、又不是幻元技，才算缺口。

    2026-11-24 修复：此前只把 `ELEMENT_PLUGIN_SKILLS / ELEMENT_EMPOWERMENT_SKILLS` 当「已知」，
    导致 7 条通用元素技（走 `ELEMENT_SKILLS` + 通用插件）与 7 条幻元技（类型 2，配置驱动）
    被误报成人工缺口。现在四类都算已建模，只有真正未登记的才是缺口。
    """
    skill = _skill_of(spirit, "元素技")
    if skill is None:
        return []
    skill_id = int_or_none(skill.get("skill_id"))
    known = (set(int_list(element_skill_ids)) | set(int_list(empowerment_skill_ids)))
    if skill_id is None or skill_id in known:
        return []
    if _is_self_element_skill(skill, skill_id, self_element_skill_ids):
        return []
    return [{"skill_id": skill_id, "name": skill.get("name") or "", "desc": _skill_desc(skill),
             "reason": "元素技 %s 需要人工同步登记 inputs.ELEMENT_SKILLS / "
                       "ELEMENT_PLUGIN_SKILLS / ELEMENT_EMPOWERMENT_SKILLS" % skill_id}]


def psychic_gaps_of(spirit):
    """通灵技缺口：整段原文解析不了、或收集规则有没实现的，都只能人工补规则。"""
    skill = _skill_of(spirit, "通灵技")
    if skill is None:
        return []
    desc = _skill_desc(skill)
    if not desc:
        return []
    from .psychic_runtime import psychic_gaps

    _, notes = psychic_gaps(desc)
    return list(notes or ())


def almighty_gaps_of(row):
    """龙尊 Almighty 专属技能里没支持的条目（`lingchu_status` 的 `almighty` 一栏）。"""
    almighty = (row or {}).get("almighty")
    if not isinstance(almighty, dict):
        return []
    return [{"label": item.get("label"), "reason": item.get("reason")}
            for item in (almighty.get("items") or [])
            if isinstance(item, dict) and not item.get("supported")]


def _unique(items):
    """去重保序（中文原因列表用）。"""
    out = []
    for item in items or ():
        if item and item not in out:
            out.append(item)
    return out


def classify_gaps(lingchu, status_report, hero_plugins=None, element_skill_ids=(),
                  empowerment_skill_ids=(), self_element_skill_ids=(), added_races=()):
    """把建模缺口分成「可自动建模」与「只能人工」两类（一个缺口都不丢）。

    输入：

    - `lingchu`：`output/lingchu.json`（读技能原文：英雄技 / 元素技 / 通灵技）；
    - `status_report`：`lingchu_status(...)` 的结果（未建模子句、未建模词条、龙尊一栏）；
    - `hero_plugins`：`heroes.build_hero_registry()`（{技能号: 插件}）；
    - `element_skill_ids` / `empowerment_skill_ids`：`inputs` 里两个元素技集合；
    - `added_races`：本次相对上次扫描新增的 race_id（打 `is_new`，不改变分类）。

    返回（键固定，前端与报告都按它读）：

        {"total": int, "covered": int, "partial": int, "unmodeled": int,
         "added_races": [...],
         "auto_candidates": [{"race_id", "name", "quality", "is_new", "clauses", "entries",
                              "hero_gaps"}],
         "manual_only": [{"race_id", "name", "quality", "is_new", "reasons", "element_gaps",
                          "psychic_gaps", "almighty_gaps"}]}

    同一只精灵可以**同时**出现在两边（既有能自动建模的子句、又有只能人工的元素技/通灵技）：
    `auto_candidates` 里只放可自动的那些缺口，`manual_only` 里放人工项与中文原因，
    两边都写明 race_id，不丢任何一条。通灵技缺口同时会从 `clauses` 里扣掉（那是同一句，
    不能既算「自动」又算「人工」）。
    """
    spirits = _spirit_index(lingchu)
    rows = [row for row in ((status_report or {}).get("spirits") or []) if isinstance(row, dict)]
    hero = dict(hero_plugins or {})
    new_races = set(int_list(added_races))
    auto_candidates, manual_only = [], []
    for row in rows:
        race = int_or_none(row.get("race_id"))
        if race is None:
            continue
        spirit = spirits.get(race) or {}
        name = row.get("name") or spirit.get("name") or ""
        quality = row.get("quality") or spirit.get("quality") or ""
        is_new = race in new_races
        psychic = psychic_gaps_of(spirit)
        hero_items = hero_gaps_of(spirit, hero)
        element_items = element_gaps_of(spirit, element_skill_ids, empowerment_skill_ids,
                                          self_element_skill_ids)
        almighty_items = almighty_gaps_of(row)
        psychic_set = set(psychic)
        clauses = [item for item in (row.get("clauses") or []) if item not in psychic_set]
        entries = list(row.get("entries") or [])
        if clauses or entries or hero_items:
            auto_candidates.append({"race_id": race, "name": name, "quality": quality,
                                    "is_new": is_new, "clauses": clauses, "entries": entries,
                                    "hero_gaps": hero_items})
        reasons = [item["reason"] for item in element_items]
        reasons.extend(psychic)
        for item in almighty_items:
            reasons.append("龙尊专属技能「%s」%s" % (item.get("label") or "未知",
                                                  item.get("reason") or "暂未支持"))
        if element_items or psychic or almighty_items:
            manual_only.append({"race_id": race, "name": name, "quality": quality,
                                "is_new": is_new, "reasons": _unique(reasons),
                                "element_gaps": element_items, "psychic_gaps": list(psychic),
                                "almighty_gaps": almighty_items})
    states = (status_report or {}).get("states") or {}
    covered = int_or_none(states.get("已覆盖"))
    partial = int_or_none(states.get("部分"))
    unmodeled = int_or_none(states.get("未建模"))
    if covered is None or partial is None or unmodeled is None:
        counts = {"已覆盖": 0, "部分": 0, "未建模": 0}
        for row in rows:
            if row.get("state") in counts:
                counts[row["state"]] += 1
        covered, partial, unmodeled = counts["已覆盖"], counts["部分"], counts["未建模"]
    auto_candidates.sort(key=lambda item: item["race_id"], reverse=True)
    manual_only.sort(key=lambda item: item["race_id"], reverse=True)
    return {"total": len(rows), "covered": covered, "partial": partial, "unmodeled": unmodeled,
            "added_races": sorted(new_races), "auto_candidates": auto_candidates,
            "manual_only": manual_only}


def gap_counts(gaps):
    """缺口分类结果 → 汇总数字（报告与网页状态都按它显示）。"""
    data = gaps if isinstance(gaps, dict) else {}
    auto = data.get("auto_candidates") or []
    manual = data.get("manual_only") or []
    return {"total": data.get("total"), "covered": data.get("covered"),
            "partial": data.get("partial"), "unmodeled": data.get("unmodeled"),
            "auto_candidates": len(auto), "manual_only": len(manual),
            "auto_race_ids": [item.get("race_id") for item in auto if isinstance(item, dict)],
            "manual_race_ids": [item.get("race_id") for item in manual if isinstance(item, dict)],
            "added_races": list(data.get("added_races") or [])}


# ------------------------------------------------------------------ 快照 / 写面审计 / 回滚


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _digest_file(path, digest=None):
    with open(path, "rb") as stream:
        data = stream.read()
    return (digest or _sha256)(data)


def _digest_of(record):
    """快照里一条记录 → sha256 字符串（容忍直接给字符串的手写快照）。"""
    if isinstance(record, dict):
        return record.get("sha256")
    return record


def _join(program_dir, rel):
    return os.path.join(program_dir, *str(rel).split("/"))


def _relative(program_dir, path):
    return os.path.relpath(path, program_dir).replace(os.sep, "/")


def _walk_text_files(root):
    """遍历一个目录下的源码类文件（跳过 `__pycache__` 与 `.pyc`），返回绝对路径列表。"""
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
        for name in sorted(names):
            suffix = os.path.splitext(name)[1].lower()
            if suffix in SKIP_SUFFIXES or suffix not in CODE_SUFFIXES:
                continue
            found.append(os.path.join(folder, name))
    return found


def _plugin_files(root):
    """`plugins/` 下每个文件的绝对路径（跳过编译缓存与临时文件）。"""
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
        for name in sorted(names):
            suffix = os.path.splitext(name)[1].lower()
            if suffix in SKIP_SUFFIXES or name.endswith(".tmp"):
                continue
            found.append(os.path.join(folder, name))
    return found


def _plugin_record(path, digest=None):
    """一个插件文件 → {sha256, status, json_error}（status 读不出来时为 None）。"""
    try:
        sha = _digest_file(path, digest)
    except OSError as exc:
        return {"sha256": None, "status": None, "json_error": "读不了：%s" % exc}
    record = {"sha256": sha, "status": None, "json_error": None}
    if path.lower().endswith(".json"):
        try:
            with open(path, "r", encoding="utf-8-sig") as stream:
                data = json.load(stream)
        except OSError as exc:
            record["json_error"] = "读不了：%s" % exc
            return record
        except ValueError as exc:
            record["json_error"] = "不是合法 JSON：%s" % exc
            return record
        if not isinstance(data, dict):
            record["json_error"] = "顶层不是对象"
            return record
        record["status"] = data.get("status")
    return record


def _copy_to_backup(source, target):
    """把一个文件复制进备份目录（先写临时文件再 `os.replace`，不留半个备份）。"""
    folder = os.path.dirname(os.path.abspath(target))
    os.makedirs(folder, exist_ok=True)
    temp = target + ".tmp"
    try:
        shutil.copy2(source, temp)
        os.replace(temp, target)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise
    return target


def _root_python_files(program):
    try:
        names = os.listdir(program)
    except OSError:
        return []
    return [os.path.join(program, name) for name in sorted(names)
            if name.endswith(".py") and os.path.isfile(os.path.join(program, name))]


def snapshot_tree(program_dir, backup_dir=None, digest=None, now=None):
    """拍一份写面快照（dsh 跑之前 / 之后各拍一次）。

    记录两类文件：

    - `plugins/` 下全部文件：相对 POSIX 路径 → `{sha256, status, json_error}`；
      `status` 属于 `PROTECTED_STATUSES` 的路径另进 `protected`（自动建模绝不许改）；
    - `CODE_WATCH_DIRS` 与根目录 `*.py`：源码类文件（见 `CODE_SUFFIXES`）的相对路径 → sha256。

    给了 `backup_dir` 时**把 plugins/ 与源码文件都复制进去**（扁平镜像，`<备份>/<相对路径>`）：
    源码也必须能回滚——`audit_changes` 的规则 1 是「任何非 plugins/ 变更直接违规」，
    真被改了却修不回来等于红线失效。
    """
    program = os.path.abspath(program_dir)
    backup = os.path.abspath(backup_dir) if backup_dir else None
    plugins_root = os.path.join(program, "plugins")
    plugins, protected = {}, []
    for path in _plugin_files(plugins_root) if os.path.isdir(plugins_root) else []:
        rel = _relative(program, path)
        record = _plugin_record(path, digest=digest)
        plugins[rel] = record
        if record.get("status") in PROTECTED_STATUSES:
            protected.append(rel)
    code = {}
    for name in CODE_WATCH_DIRS:
        root = os.path.join(program, name)
        if not os.path.isdir(root):
            continue
        for path in _walk_text_files(root):
            code[_relative(program, path)] = _digest_file(path, digest=digest)
    for full in _root_python_files(program):
        code[_relative(program, full)] = _digest_file(full, digest=digest)
    if backup:
        os.makedirs(backup, exist_ok=True)
        for rel in list(plugins) + list(code):
            _copy_to_backup(_join(program, rel), _join(backup, rel))
    return {"schema": SCHEMA, "taken_at": time.time() if now is None else float(now),
            "program_dir": program, "plugins": plugins, "protected": sorted(protected),
            "code": code, "backup": backup,
            "counts": {"plugins": len(plugins), "protected": len(protected), "code": len(code)}}


def plugin_path_allowed(rel):
    """新增 / 修改的插件是否落在允许的写面里。

    只允许 `plugins/{entries,hero}/*.json` 与
    `plugins/spirits/<品质>/<raceId>-<名字>.json`；`plugins/spirits/` 根目录不算。
    """
    parts = str(rel or "").split("/")
    if len(parts) < 2 or parts[0] != "plugins":
        return False
    if len(parts) == 3 and parts[1] in ("entries", "hero") and parts[2].endswith(".json"):
        return True
    if (len(parts) == 4 and parts[1] == "spirits" and parts[3].endswith(".json")
            and _SPIRIT_FILE.match(parts[3])):
        return True
    return False


def _status_of(record, rel, program_dir):
    """插件文件的状态 → `(status, 错误原因)`；快照里带了就读快照，否则读实际文件。"""
    if isinstance(record, dict):
        if record.get("json_error"):
            return None, record["json_error"]
        if "status" in record:
            return record.get("status"), None
    if not program_dir:
        return None, None
    path = _join(os.path.abspath(program_dir), rel)
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except OSError as exc:
        return None, "读不了：%s" % exc
    except ValueError as exc:
        return None, "不是合法 JSON：%s" % exc
    if not isinstance(data, dict):
        return None, "顶层不是对象"
    return data.get("status"), None


def _code_changes(before_code, after_code):
    old, new = before_code or {}, after_code or {}
    out = []
    for rel in sorted(set(old) - set(new)):
        out.append({"path": rel, "change": "deleted"})
    for rel in sorted(set(new) - set(old)):
        out.append({"path": rel, "change": "added"})
    for rel in sorted(set(old) & set(new)):
        if _digest_of(old[rel]) != _digest_of(new[rel]):
            out.append({"path": rel, "change": "modified"})
    return out


_CHANGE_TEXT = {"added": "新增", "modified": "修改", "deleted": "删除"}


def audit_changes(before, after, program_dir=None):
    """审 dsh 的写面：只许在三个插件子目录里新增 / 修改「待验证」JSON，别的都不许。

    规则（规格 §1「写面审计」）：

    1. `code_changes` 必须为空（任何非 `plugins/` 文件变动直接违规）；
    2. `deleted` 必须为空（禁止删除现有插件）；
    3. `added` / `modified` 必须落在 `plugins/entries/*.json`、
       `plugins/spirits/<品质>/<raceId>-*.json`、`plugins/hero/*.json`；
    4. 不许改动 `before["protected"]` 里任何受保护插件（`文档确认` / `实战验证`）；
    5. `added` / `modified` 必须是合法 UTF-8 JSON 且 `status == "待验证"`。

    返回 `{"ok", "violations", "added", "modified", "deleted", "code_changes"}`；
    `violations` 每项 `{rule, path, reason}`，`rule` 取
    `code` / `deleted` / `path` / `protected` / `content` / `json`
    （`json` = 文件不是合法 JSON：调用方按规格让**门禁 2 的静态加载**去失败，
    这样端到端用例「损坏 JSON → 门禁 2 失败」与「越界 → 门禁 1 失败」都成立）。
    """
    before = before or {}
    after = after or {}
    old_plugins = before.get("plugins") or {}
    new_plugins = after.get("plugins") or {}
    added = sorted(set(new_plugins) - set(old_plugins))
    deleted = sorted(set(old_plugins) - set(new_plugins))
    modified = sorted(rel for rel in (set(old_plugins) & set(new_plugins))
                      if _digest_of(old_plugins[rel]) != _digest_of(new_plugins[rel]))
    code_changes = _code_changes(before.get("code") or {}, after.get("code") or {})
    protected = set(before.get("protected") or ())
    violations = []
    for change in code_changes:
        violations.append({"rule": "code", "path": change["path"],
                           "reason": "只允许在 plugins/ 下新增插件，%s 被%s"
                                     % (change["path"], _CHANGE_TEXT.get(change["change"],
                                                                        change["change"]))})
    for rel in deleted:
        violations.append({"rule": "deleted", "path": rel,
                           "reason": "禁止删除现有插件：%s" % rel})
    for rel in added + modified:
        if not plugin_path_allowed(rel):
            violations.append({"rule": "path", "path": rel,
                               "reason": "只允许写 plugins/entries/*.json、"
                                         "plugins/spirits/<品质>/<种族号>-*.json、"
                                         "plugins/hero/*.json：%s" % rel})
    for rel in modified:
        if rel in protected:
            violations.append({"rule": "protected", "path": rel,
                               "reason": "受保护插件（文档确认 / 实战验证）不允许自动修改：%s" % rel})
    for rel in added + modified:
        status, error = _status_of(new_plugins.get(rel), rel, program_dir)
        if error:
            violations.append({"rule": "json", "path": rel,
                               "reason": "%s 不是合法 UTF-8 JSON 对象：%s" % (rel, error)})
        elif status != PENDING_STATUS:
            violations.append({"rule": "content", "path": rel,
                               "reason": "新插件必须写成 status=\"%s\"（现在是 %r）：%s"
                                         % (PENDING_STATUS, status, rel)})
    return {"ok": not violations, "violations": violations, "added": added,
            "modified": modified, "deleted": deleted, "code_changes": code_changes}


def _restore_file(program_dir, backup_dir, rel):
    """从备份恢复一个文件（原子）：返回中文问题或 None。"""
    source = _join(os.path.abspath(backup_dir), rel)
    target = _join(os.path.abspath(program_dir), rel)
    if not os.path.isfile(source):
        return "备份里没有 %s" % rel
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    temp = target + ".restore.tmp"
    try:
        shutil.copy2(source, temp)
        os.replace(temp, target)
    except OSError as exc:
        try:
            os.unlink(temp)
        except OSError:
            pass
        return "恢复 %s 失败：%s" % (rel, exc)
    return None


def rollback_plugins(program_dir, backup_dir, added_files, modified_files,
                     deleted_files=(), code_changes=()):
    """把 dsh 的改动精确撤掉：删本次新增、从备份恢复被改（含误删）的文件。

    `code_changes` 给出来时一并回滚源码（快照会把源码也备份，所以源码也能恢复）；
    先删后恢复的顺序不变：新增的文件不在备份里，必须删掉才算「恢复原样」。
    返回 `{"ok", "deleted", "restored", "errors"}`（错误是中文，写进报告）。
    """
    program = os.path.abspath(program_dir)
    backup = os.path.abspath(backup_dir) if backup_dir else None
    removed, restored, errors = [], [], []
    for rel in list(added_files or []):
        path = _join(program, rel)
        try:
            if os.path.exists(path):
                os.unlink(path)
                removed.append(rel)
        except OSError as exc:
            errors.append("删除新增文件 %s 失败：%s" % (rel, exc))
    restore_list = list(modified_files or []) + list(deleted_files or [])
    added_code = []
    for change in code_changes or ():
        if isinstance(change, dict):
            rel, kind = change.get("path"), change.get("change")
        else:
            rel, kind = change, None
        if not rel:
            continue
        if kind == "added":                       # 新建的源码文件备份里没有，删掉才算恢复原样
            added_code.append(rel)
        else:
            restore_list.append(rel)
    for rel in added_code:
        path = _join(program, rel)
        try:
            if os.path.exists(path):
                os.unlink(path)
                removed.append(rel)
        except OSError as exc:
            errors.append("删除新增文件 %s 失败：%s" % (rel, exc))
    for rel in restore_list:
        if not backup:
            errors.append("没有备份目录，无法恢复 %s" % rel)
            continue
        problem = _restore_file(program, backup, rel)
        if problem:
            errors.append(problem)
        else:
            restored.append(rel)
    return {"ok": not errors, "deleted": removed, "restored": restored, "errors": errors}
