# -*- coding: utf-8 -*-
"""求解桥接：实时监听（LiveSession）、守阵摘要、克制缓存与破阵求解透出。

设计口径（见 docs/superpowers/specs/2026-12-10-air奥奇-maa-agent后台自动对战-design.md §5/§6）：
- 只包装既有能力：对手精确数据来自 aoqi_sim.live.LiveWatcher（只读内存旁路），
  破阵求解复用 aoqi_sim.solver.runner.solve_single（或其 CLI 子进程兜底），绝不重造求解器；
- 输出强制携带模拟参考声明（Wilson 95% 区间 + 相对排序），不承诺真实胜率；
- 求解器环境缺失或无合法候选时返回结构化错误，绝不静默编造胜率；
- 克制缓存落盘 output/maa_agent/counter_cache.json（同目录临时文件 + os.replace 原子写盘），
  Phase 3 排位 L1 克制表直接复用同一格式；
- 扫描到的原始快照落地 output/maa_agent/snapshots/<key>.json，独立 CLI 进程可直接读盘求解。
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_ROSTER_PATH = os.path.join(REPO_ROOT, "output", "roster.json")
DEFAULT_SNAPSHOTS_DIR = os.path.join(REPO_ROOT, "output", "maa_agent", "snapshots")
DEFAULT_COUNTER_CACHE_PATH = os.path.join(REPO_ROOT, "output", "maa_agent", "counter_cache.json")
DEFAULT_SOLVER_PYTHON_CANDIDATES = (
    r"D:\aoqi-envs\aoqi-solver\Scripts\python.exe",
    os.path.join(REPO_ROOT, ".venv-solver", "Scripts", "python.exe"),
)
DEFAULT_SOLVER_PYTHON = DEFAULT_SOLVER_PYTHON_CANDIDATES[0]


def _resolve_solver_python():
    """按优先级寻找可用求解解释器：环境变量 > D:\aoqi-envs\aoqi-solver > .venv-solver。"""
    env_py = (os.environ.get("AOQI_SOLVER_PYTHON") or "").strip()
    candidates = ([env_py] if env_py else []) + list(DEFAULT_SOLVER_PYTHON_CANDIDATES)
    if DEFAULT_SOLVER_PYTHON and DEFAULT_SOLVER_PYTHON not in candidates:
        candidates.insert(0, DEFAULT_SOLVER_PYTHON)
    self_abs = os.path.abspath(sys.executable)
    for path in candidates:
        if path and os.path.exists(path) and os.path.abspath(path) != self_abs:
            return path
    return None

# 强制红线声明（原样透出；与 aoqi_sim.arena_config.DISCLAIMERS 同一口径）。
DISCLAIMER = "模拟参考（Wilson 95% 区间 + 相对排序），不承诺真实胜率"
DISCLAIMER_EXTRA = "星灵/星神/养成方案不随阵型代码自动同步"

# 三档预算：instant = 极速小预算（先查克制缓存，未命中用最小合法预算快速出候选）；
# fast = 竞技场日常默认（复用求解器 fast 预设）；standard = 标准预算。
BUDGETS = ("instant", "fast", "standard")

# instant 档的最小合法预算覆写：只压种群/代数/仿真上限，不动 fine/refine 种子
# 下限（求解器 validate 会拒绝过小的精评预算）。
INSTANT_OVERRIDES = {
    "pop_size": 12,
    "n_gen": 2,
    "max_sim_calls": 260,
    "holdout_seeds": 0,
}

# 无合法候选时的结构化错误码。
ERR_SNAPSHOT_NOT_FOUND = "snapshot_not_found"
ERR_SOLVER_UNAVAILABLE = "solver_unavailable"
ERR_SOLVER_FAILED = "solver_failed"
ERR_NO_CANDIDATES = "no_legal_candidates"


def _as_int(value):
    """宽松转 int：bool/非数字返回 None（与 aoqi_sim.live._as_int 同口径）。"""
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


def _atomic_write_json(path, data):
    """JSON 原子写盘：同目录临时文件 + os.replace，失败不留半成品。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, ".%s.%d.tmp" % (os.path.basename(path), os.getpid()))
    with open(tmp, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.replace(tmp, path)
    return path


def _16_6_11_context(snapshot):
    """定位真实 16_6_11 的对手载荷 p 与顶层消息（2026-12-10 实抓样本证实）。

    真实形状（output/maa_agent/poc/paiwei_match_messages.json）：
    顶层键 _cmd/ai/bi/cl(60字节字符串!)/isk/lmt/p/r/rn/rs/ruid/score；
    对手在 p={uid, n, sp, isd, cf, cl(list,8只), fts}，p 本身就是对手载荷
    （没有 p.rival 这一层，旧推断作废，仅作兼容兜底）。
    返回 (payload, top)：payload 是带 cf/cl 的对手字典，top 是顶层消息字典；
    认不出返回 (None, 顶层候选字典)。快照可为原始消息本身、{message: 原始消息}
    或 LiveWatcher 已归一快照（后者认不出、返回 None，走 item 路径）。
    """
    snap = snapshot if isinstance(snapshot, dict) else {}
    tops = []
    if isinstance(snap.get("message"), dict):
        tops.append(snap["message"])
    tops.append(snap)
    for top in tops:
        if not isinstance(top, dict):
            continue
        payload = top.get("p") if isinstance(top.get("p"), dict) else None
        if payload is not None:
            for cand in (payload, payload.get("rival"), payload.get("r")):
                if isinstance(cand, dict) and isinstance(cand.get("cf"), dict) and cand.get("cf", {}).get("ps") is not None:
                    return cand, top
        # 顶层本身即对手载荷（cf + cl list 同级）的兜底形态。
        if isinstance(top.get("cf"), dict) and isinstance(top.get("cl"), list):
            return top, top
    return None, (tops[0] if tops else {})


def _16611_top_fields(snapshot):
    """16_6_11 顶层兜底字段：{name: rn, uid: ruid, bi, score}（都缺给 None）。"""
    _payload, top = _16_6_11_context(snapshot)
    top = top if isinstance(top, dict) else {}
    return {"name": top.get("rn") if isinstance(top.get("rn"), str) else None,
            "uid": _as_int(top.get("ruid")),
            "bi": _as_int(top.get("bi")),
            "score": _as_int(top.get("score"))}



def _cf_dicts_of(snapshot):
    """从快照里依次找出所有可能的 cf 字典（真实 LiveWatcher 落盘形态优先）。

    真实落盘快照（aoqi_sim.live.build_snapshot）：
    snap.item.formation 本身就是 cf（含 ps/zdl），snap.formation
    是轻量棋盘形状（ps 为列表，非实例号串）。旧代码只认
    item.formation.cf.ps，对真实形态全部取空 → summary_pets=[]。
    这里按顺序收集候选并挑第一个带可用 ps 的，同时兼容
    落盘原始 / public_snapshot / opponent dict / 旧 fixture 形态。
    """
    snap = snapshot if isinstance(snapshot, dict) else {}
    item = snap.get("item") if isinstance(snap.get("item"), dict) else snap
    if not isinstance(item, dict):
        item = {}
    message = snap.get("message") if isinstance(snap.get("message"), dict) else {}
    payload = message.get("p") if isinstance(message.get("p"), dict) else {}
    rival = payload.get("rival") if isinstance(payload.get("rival"), dict) else {}
    rival2 = payload.get("r") if isinstance(payload.get("r"), dict) else {}
    item_rival = item.get("rival") if isinstance(item.get("rival"), dict) else {}
    formation = item.get("formation") if isinstance(item.get("formation"), dict) else {}
    p16611, _top16611 = _16_6_11_context(snap)
    p16611 = p16611 if isinstance(p16611, dict) else {}
    candidates = [
        p16611.get("cf") if isinstance(p16611.get("cf"), dict) else {},
        formation,
        formation.get("cf") if isinstance(formation.get("cf"), dict) else {},
        item.get("cf") if isinstance(item.get("cf"), dict) else {},
        payload.get("cf") if isinstance(payload.get("cf"), dict) else {},
        rival.get("cf") if isinstance(rival.get("cf"), dict) else {},
        rival2.get("cf") if isinstance(rival2.get("cf"), dict) else {},
        item_rival.get("cf") if isinstance(item_rival.get("cf"), dict) else {},
        snap.get("cf") if isinstance(snap.get("cf"), dict) else {},
        snap.get("formation") if isinstance(snap.get("formation"), dict) else {},
    ]
    return [c for c in candidates if isinstance(c, dict)]


def _instance_ids_from_ps(ps):
    """cf.ps（'实例号#实例号#...' 字符串）→ 实例号列表（空位保留占位）。"""
    if isinstance(ps, str) and ps:
        return [_as_int(part.strip()) for part in ps.split("#")[:9]]
    return []


def _cf_and_instance_ids(snapshot):
    """返回 (带可用 ps 的 cf, 实例号列表)；三形态都认，认不出给 ({}, [])。"""
    for cf in _cf_dicts_of(snapshot):
        ids = _instance_ids_from_ps(cf.get("ps"))
        if ids:
            return cf, ids
    return {}, []


def _records_of(snapshot):
    """取精灵记录源：item.pets/record/cl（兼容 dict 形态），都空返回 []。

    16_6_11 真实形态优先取 p.cl（仅 list 才算记录）；顶层 cl 是 60 字节字符串，
    绝不误读（字符串逐字符迭代会冒充精灵，故下面所有 cl 只认 list/dict）。
    """
    snap = snapshot if isinstance(snapshot, dict) else {}
    item = snap.get("item") if isinstance(snap.get("item"), dict) else snap
    if not isinstance(item, dict):
        item = {}
    msg = snap.get("message") if isinstance(snap.get("message"), dict) else {}
    payload = msg.get("p") if isinstance(msg.get("p"), dict) else {}
    rival = payload.get("rival") if isinstance(payload.get("rival"), dict) else {}
    rival2 = payload.get("r") if isinstance(payload.get("r"), dict) else {}
    item_rival = item.get("rival") if isinstance(item.get("rival"), dict) else {}
    p16611, _top16611 = _16_6_11_context(snap)
    p16611 = p16611 if isinstance(p16611, dict) else {}
    for src in (item.get("pets"), item.get("records"), item.get("cl"),
                p16611.get("cl") if isinstance(p16611.get("cl"), list) else None,
                rival.get("cl"), rival.get("pets"), rival.get("records"),
                rival2.get("cl"), rival2.get("pets"),
                item_rival.get("cl"), item_rival.get("pets"),
                snap.get("pets"), snap.get("records"), snap.get("cl")):
        if isinstance(src, (list, dict)) and src:
            return list(src.values()) if isinstance(src, dict) else list(src)
    return []

def race_ids_of_snapshot(snapshot):
    """守阵规范指纹用：按 cf.ps 站位顺序抽出种族号列表（缺失记 0）。

    快照可能来自 LiveWatcher 原始快照（含 item.formation.cf）或落盘 JSON
    或 opponent dict（含 cf）。三种形态都尽量认，认不出返回空列表。
    """
    _cf, inst_ids = _cf_and_instance_ids(snapshot)
    by_instance = {}
    for record in _records_of(snapshot):
        if isinstance(record, dict):
            inst = _as_int(record.get("id"))
            if inst is not None:
                by_instance[inst] = record
    races = []
    for inst in inst_ids:
        record = by_instance.get(inst) if inst is not None else None
        races.append(_as_int(record.get("r")) if record else None)
    while races and races[-1] is None:
        races.pop()
    return [r for r in races if isinstance(r, int) and r]


def defender_fingerprint(snapshot):
    """克制缓存的规范指纹：优先 snapshot_key，其次 cf.ps + race_ids 哈希。

    snapshot_key 本身就是 canonical JSON 的 sha1 前 12 位（同守针天然同 key）；
    落盘快照若没有 key（opponent dict），用站位 + 种族号序列兜底成稳定哈希。
    """
    if isinstance(snapshot, dict):
        key = snapshot.get("key") or snapshot.get("snapshot_key")
        if isinstance(key, str) and key:
            return key
    races = race_ids_of_snapshot(snapshot)
    raw = "|".join(str(r) for r in races)
    return "fp-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _defense_buff_of_snapshot(snapshot):
    """从任意快照形态抠防御之力 bi（16_6_2 顶层 / buff_id / defense_buff / p.rival 内层）。"""
    snap = snapshot if isinstance(snapshot, dict) else {}
    msg = snap.get("message") if isinstance(snap.get("message"), dict) else {}
    item = snap.get("item") if isinstance(snap.get("item"), dict) else snap
    for src in (snap, msg, item):
        if not isinstance(src, dict):
            continue
        for key in ("defense_buff", "buff_id", "bi"):
            val = _as_int(src.get(key)) if key in src else None
            if val is not None:
                return val
    return None


def structural_fingerprint(snapshot, *, mode=None):
    """结构指纹：mode + defense_buff + 排序种族集合（跨玩家/重抓 snapshot_key 变了也能命中）。

    种族集合用 sorted（站位顺序变化不影响命中）；bi 区分排位防御之力档位。
    认不出种族时退回有序序列哈希，保证永不崩、永不空串冒充命中。
    """
    snap = snapshot if isinstance(snapshot, dict) else {}
    m = str(mode or snap.get("mode") or snap.get("cmd") or "").strip().lower()
    # cmd 归一：16_6_2/16_6_11 都算排位，其余按原样小写保留可区分竞技场。
    if m in ("16_6_2", "16_6_11", "paiwei_defend", "paiwei_match_rival"):
        m = "paiwei"
    races = race_ids_of_snapshot(snap)
    buff = _defense_buff_of_snapshot(snap)
    payload = "struct|%s|%s|%s" % (m, buff, ",".join(str(r) for r in sorted(races)))
    return "sf-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def summarize_snapshot(snapshot):
    """内部/落盘快照 → 对外摘要：位置/身份/防御之力/未建模告警（永不抛错）。

    输入形态兼容三种：LiveWatcher 原始快照（key/item/message/formation/names/warnings）、
    public_snapshot（轻量项）、落盘的原始快照 JSON。缺信息时给空值 + 告警，不崩。
    """
    snap = snapshot if isinstance(snapshot, dict) else {}
    item = snap.get("item") if isinstance(snap.get("item"), dict) else snap
    if not isinstance(item, dict):
        item = {}
    cf, inst_ids = _cf_and_instance_ids(snap)
    message = snap.get("message") if isinstance(snap.get("message"), dict) else {}
    # 防御之力仅排位有（16_6_2 顶层 bi）；竞技场无此键，保持 None 不编造。
    defense_buff = snap.get("defense_buff")
    if defense_buff is None:
        for src in (item, message, snap):
            if isinstance(src, dict) and "buff_id" in src:
                defense_buff = _as_int(src.get("buff_id"))
                break
            if isinstance(src, dict) and "bi" in src:
                defense_buff = _as_int(src.get("bi"))
                break
            if isinstance(src, dict) and "defense_buff" in src:
                defense_buff = _as_int(src.get("defense_buff"))
                break
    records = _records_of(snap)
    by_instance = {}
    for record in records:
        if isinstance(record, dict):
            inst = _as_int(record.get("id"))
            if inst is not None:
                by_instance[inst] = record
    names = snap.get("names") if isinstance(snap.get("names"), dict) else {}
    # 槽位 -> 身份：契约/召唤（sepi 指向）占格，主精灵之同格附属（cepi）挂主人格。
    contract_ids = set()
    for inst in inst_ids:
        rec = by_instance.get(inst) if inst is not None else None
        if rec:
            linked = _as_int(rec.get("sepi"))
            if linked is not None and linked > 0:
                contract_ids.add(linked)
    summary_pets = []
    for slot, inst in enumerate(inst_ids):
        if inst is None or inst <= 0:
            continue
        rec = by_instance.get(inst)
        if not rec:
            summary_pets.append({"slot": slot, "race_id": None, "name": None,
                                 "identity": "主精灵", "warning": "站位精灵记录缺失"})
            continue
        race = _as_int(rec.get("r"))
        name = rec.get("n") or (names.get(str(race)) if race is not None else None)
        summary_pets.append({"slot": slot, "race_id": race,
                             "name": name if isinstance(name, str) and name else None,
                             "identity": "契约精灵" if inst in contract_ids else "主精灵"})
        companion = _as_int(rec.get("cepi"))
        if companion is not None and companion > 0 and companion not in inst_ids:
            crec = by_instance.get(companion)
            if crec:
                crace = _as_int(crec.get("r"))
                cname = crec.get("n") or (names.get(str(crace)) if crace is not None else None)
                summary_pets.append({"slot": slot, "race_id": crace,
                                     "name": cname if isinstance(cname, str) and cname else None,
                                     "identity": "同格附属", "owner_slot": slot})
    warnings = []
    for w in (snap.get("warnings") or []):
        if isinstance(w, str) and w and w not in warnings:
            warnings.append(w)
    for pet in summary_pets:
        if pet.get("warning") and pet["warning"] not in warnings:
            warnings.append(pet["warning"])
    if not summary_pets:
        warnings.append("守阵摘要为空：快照没有可识别的站位精灵（请确认已点开查看守阵抓到 16_24_F）")
    # 16_6_11 真实形状已于 2026-12-10 实机样本核验（p={uid,n,sp,isd,cf,cl,fts}，
    # paiwei_match_messages.json），不再报「0 条样本待实机核验」旧告警。
    cmd_now = str(snap.get("cmd") or item.get("cmd") or snap.get("_cmd") or message.get("_cmd") or "")
    if defense_buff is None:
        defense_buff = _defense_buff_of_snapshot(snap)
    power = snap.get("power")
    if power is None:
        power = _as_int(cf.get("zdl"))
    # 16_6_11 兜底：uid/name 从 p 或顶层 rn/ruid 取；score 透出供核验。
    topf = _16611_top_fields(snap) if cmd_now == "16_6_11" else {}
    if power is None and cmd_now == "16_6_11":
        power = _as_int(cf.get("zdl"))
    opp_name = snap.get("name") or item.get("name") or ""
    opp_uid = snap.get("uid") if snap.get("uid") is not None else item.get("uid")
    _p16611, _t16611 = _16_6_11_context(snap)
    if cmd_now == "16_6_11" and isinstance(_p16611, dict):
        if not opp_name:
            opp_name = _p16611.get("n") or ""
        if opp_uid is None:
            opp_uid = _p16611.get("uid")
    if cmd_now == "16_6_11":
        if not opp_name:
            opp_name = topf.get("name") or ""
        if opp_uid is None:
            opp_uid = topf.get("uid")
    return {
        "snapshot_key": snap.get("key") or snap.get("snapshot_key"),
        "cmd": snap.get("cmd") or item.get("cmd") or message.get("_cmd"),
        "mode": snap.get("mode") or item.get("mode"),
        "uid": opp_uid,
        "name": opp_name,
        "power": power,
        "defense_buff": defense_buff,
        "score": topf.get("score") if cmd_now == "16_6_11" else None,
        "summary_pets": summary_pets,
        "unmodeled_warnings": warnings,
    }


class CounterCache(object):
    """预计算克制结果缓存（落盘 counter_cache.json，原子写，Phase 3 排位复用）。

    文件格式：{"version": 1, "entries": {指纹: {snapshot_key, mode, arena_submode,
    budget, candidates, risk_flags, saved_at}}}。读坏了就当空缓存（不抛给上层崩流程），
    但写入失败要如实抛（调用方决定是否降级为不落盘）。
    """

    def __init__(self, path=None):
        self.path = path or DEFAULT_COUNTER_CACHE_PATH
        self._lock = threading.Lock()
        self._data = None

    def _load(self):
        if self._data is not None:
            return self._data
        data = {"version": 1, "entries": {}}
        try:
            with open(self.path, encoding="utf-8") as stream:
                loaded = json.load(stream)
            if isinstance(loaded, dict) and isinstance(loaded.get("entries"), dict):
                data = loaded
        except Exception:
            pass
        self._data = data
        return data

    def reload(self):
        with self._lock:
            self._data = None
            return self._load()

    def get(self, fingerprint):
        with self._lock:
            entries = self._load().get("entries") or {}
            entry = entries.get(fingerprint)
            return dict(entry) if isinstance(entry, dict) else None

    def get_dual(self, snapshot=None, *, exact_key=None, structural_key=None):
        """双键查找：先精确 snapshot_key，未命中再查结构指纹。

        返回 (entry, match_kind)；都没有返回 (None, None)。entry 带 cache_match_kind。
        纯字典查表，实测 <50ms（单测锁定上限）。
        """
        exact = exact_key
        structural = structural_key
        if snapshot is not None:
            if not exact:
                exact = defender_fingerprint(snapshot)
            if not structural:
                structural = structural_fingerprint(snapshot)
        with self._lock:
            entries = self._load().get("entries") or {}
            for key, kind in ((exact, "exact"), (structural, "structural")):
                if key and isinstance(entries.get(key), dict):
                    hit = dict(entries[key])
                    hit["cache_match_kind"] = kind
                    hit["cache_hit"] = True
                    return hit, kind
        return None, None

    def find_by_structural(self, structural_key):
        """按结构指纹键找条目（旧缓存条目若只存了 structural_fingerprint 字段也认）。"""
        if not structural_key:
            return None
        with self._lock:
            entries = self._load().get("entries") or {}
            direct = entries.get(structural_key)
            if isinstance(direct, dict):
                hit = dict(direct)
                hit["cache_match_kind"] = "structural"
                hit["cache_hit"] = True
                return hit
            for entry in entries.values():
                if isinstance(entry, dict) and entry.get("structural_fingerprint") == structural_key:
                    hit = dict(entry)
                    hit["cache_match_kind"] = "structural"
                    hit["cache_hit"] = True
                    return hit
        return None

    def put(self, fingerprint, entry):
        if not fingerprint or not isinstance(entry, dict):
            raise ValueError("克制缓存写入需要指纹与条目对象")
        with self._lock:
            data = self._load()
            entries = data.setdefault("entries", {})
            stored = dict(entry)
            stored.setdefault("saved_at", time.strftime("%Y-%m-%dT%H:%M:%S"))
            entries[fingerprint] = stored
            _atomic_write_json(self.path, data)
        return stored

    def __contains__(self, fingerprint):
        return self.get(fingerprint) is not None


def roster_status(path=None):
    """只读查看 roster.json 是否存在、mtime 与精灵数量（绝不修改它）。"""
    target = path or DEFAULT_ROSTER_PATH
    info = {"path": os.path.abspath(target), "exists": False, "mtime": None,
            "pet_count": None}
    try:
        st = os.stat(target)
        info["exists"] = True
        info["mtime"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(st.st_mtime))
        with open(target, encoding="utf-8") as stream:
            data = json.load(stream)
        pets = data.get("pets") if isinstance(data, dict) else None
        if isinstance(pets, list):
            info["pet_count"] = len(pets)
            generated = data.get("generated_at")
            if isinstance(generated, str) and generated:
                info["generated_at"] = generated
    except Exception as exc:
        info["error"] = "%s: %s" % (type(exc).__name__, exc)
    return info



def check_code_in_backpack(formation_code, roster_path=None):
    """按 base_race_id（兼容皮肤）+ source==背包 核对阵型代码精灵归属。

    - 解码阵型代码，收集全部精灵 race_id（主精灵 + a 同格附属）；
    - 以 roster.json 的 base_race_id（缺失退回 race_id 本体号）建本体索引
      （同一本体多实例时背包优先：任一背包实例即判背包）；
    - 皮肤兼容：代码里的 race_id 若是皮肤号，先用 roster 中该 race_id 的
      base_race_id 映射回本体再判；映射不到退回精确 race_id 命中。
    - 返回 ok / pets[{pos,race_id,base_race_id,name,status}] /
      missing_in_backpack（不在背包的本体号）/ summary 计数。
    - 代码解码或 roster 读取失败时如实 ok=False + error，不编造。
    """
    out = {"ok": False, "error": None, "formation_code_valid": False,
           "roster_path": os.path.abspath(roster_path or DEFAULT_ROSTER_PATH),
           "pets": [], "missing_in_backpack": [],
           "summary": {"背包": 0, "仓库": 0, "未拥有": 0}}
    code_race_ids = []
    try:
        from aoqi_client.formation_code import decode
        decoded = decode(formation_code)
        out["formation_code_valid"] = True
    except Exception as exc:
        out["error"] = "阵型代码解码失败：%s：%s" % (type(exc).__name__, exc)
        return out
    ps = decoded.get("ps") if isinstance(decoded, dict) else None
    if isinstance(ps, list):
        for entry in ps:
            if not isinstance(entry, dict):
                continue
            race = _as_int(entry.get("r"))
            if race is not None:
                code_race_ids.append((entry.get("p"), race))
            attach = entry.get("a")
            if isinstance(attach, dict):
                arace = _as_int(attach.get("r"))
                if arace is not None:
                    code_race_ids.append((attach.get("p"), arace))
    try:
        with open(out["roster_path"], encoding="utf-8") as stream:
            roster = json.load(stream)
    except Exception as exc:
        out["error"] = "roster.json 读取失败：%s：%s" % (type(exc).__name__, exc)
        return out
    pets = roster.get("pets") if isinstance(roster, dict) else None
    if not isinstance(pets, list):
        out["error"] = "roster.json 结构异常：没有 pets 列表"
        return out
    base_to_status = {}
    race_to_base = {}
    race_to_name = {}
    for pet in pets:
        if not isinstance(pet, dict):
            continue
        race = _as_int(pet.get("race_id"))
        base = _as_int(pet.get("base_race_id")) or race
        if race is None or base is None:
            continue
        race_to_base[race] = base
        race_to_name.setdefault(base, pet.get("name") or pet.get("base_name"))
        status = str(pet.get("source") or "").strip()
        prev = base_to_status.get(base)
        if prev != "背包":
            base_to_status[base] = "背包" if status == "背包" else ("仓库" if status == "仓库" else (prev or status))
    for pos, race in code_race_ids:
        base = race_to_base.get(race, race)
        status = base_to_status.get(base)
        label = status if status in ("背包", "仓库") else "未拥有"
        out["summary"][label] = out["summary"].get(label, 0) + 1
        if label != "背包":
            out["missing_in_backpack"].append(base)
        out["pets"].append({"pos": pos, "race_id": race, "base_race_id": base,
                            "name": race_to_name.get(base) or race_to_name.get(race),
                            "status": label})
    out["ok"] = bool(code_race_ids) and not out["missing_in_backpack"]
    return out

class LiveSession(object):
    """包装 aoqi_sim.live.LiveWatcher：延迟 import，支持测试注入假 watcher。

    构造参数 watcher=None 时首次 start() 才真正 import LiveWatcher；
    注入的假 watcher 只需要具备 start/stop/state/snapshot(key) 形状即可离线测试。
    list_snapshots 对外给 public 轻量项；get_snapshot 给原始快照（深拷贝，含 item/message）。
    """

    def __init__(self, watcher=None, roster_path=None, snapshots_dir=None,
                 clock=None, sleep_fn=None):
        self._watcher = watcher
        self.roster_path = roster_path or DEFAULT_ROSTER_PATH
        self.snapshots_dir = snapshots_dir or DEFAULT_SNAPSHOTS_DIR
        self._clock = clock if callable(clock) else time.time
        self._sleep = sleep_fn if callable(sleep_fn) else time.sleep
        self._started = False

    @property
    def watcher(self):
        """惰性构造真实 LiveWatcher（延迟 import，缺采集环境时 import 本身不崩）。"""
        if self._watcher is None:
            from aoqi_sim.live import LiveWatcher
            self._watcher = LiveWatcher()
        return self._watcher

    def start(self):
        """启动监听（幂等：重复 start 直接返回当前 status）。"""
        state = self.watcher.start()
        self._started = True
        return self.status(state=state)

    def stop(self):
        """停止监听（幂等）。"""
        state = self.watcher.stop()
        self._started = False
        return self.status(state=state)

    def status(self, state=None):
        """对外状态：监听相位/统计 + roster.json 只读体检 + 快照数。"""
        if state is None:
            try:
                state = self.watcher.state()
            except Exception as exc:
                state = {"phase": "error", "error": "%s: %s" % (type(exc).__name__, exc)}
        if not isinstance(state, dict):
            state = {"phase": "error", "error": "监听状态异常：%r" % (state,)}
        snaps = state.get("snapshots") or []
        return {
            "live_watcher_running": bool(state.get("running")) or state.get("phase") in ("starting", "watching"),
            "phase": state.get("phase"),
            "pid": state.get("pid"),
            "error": state.get("error"),
            "notes": list(state.get("notes") or []),
            "stats": dict(state.get("stats") or {}),
            "commands": dict(state.get("commands") or {}),
            "snapshot_count": len(snaps),
            "roster": roster_status(self.roster_path),
        }

    def list_snapshots(self):
        """当前快照的轻量列表（public 口径：key/cmd/mode/uid/name/power/formation/names/code）。"""
        state = self.watcher.state()
        if not isinstance(state, dict):
            return []
        return list(state.get("snapshots") or [])

    def get_snapshot(self, key):
        """按 key 取原始快照；内存没有再读落盘 snapshots/<key>.json；都没有返回 None。"""
        if not key or not isinstance(key, str):
            return None
        getter = getattr(self.watcher, "snapshot", None)
        if callable(getter):
            try:
                raw = getter(key)
            except Exception:
                raw = None
            if isinstance(raw, dict):
                return raw
        return load_snapshot_from_disk(key, snapshots_dir=self.snapshots_dir)

    def wait_new_snapshot(self, prev_keys, timeout=4.0):
        """轮询等待出现不在 prev_keys 里的新快照；超时返回 None（不抛）。

        prev_keys 可以是 set/list/tuple。轮询间隔 0.25s（或注入 clock/sleep 后按假时钟），
        快照按 list_snapshots 的顺序（新到在前）返回第一个新 key 对应的原始快照。
        """
        prev = set(prev_keys or ())
        try:
            budget = max(0.0, float(timeout))
        except (TypeError, ValueError):
            budget = 4.0
        deadline = self._clock() + budget
        while True:
            for pub in self.list_snapshots():
                key = pub.get("key") if isinstance(pub, dict) else None
                if key and key not in prev:
                    raw = self.get_snapshot(key)
                    if isinstance(raw, dict):
                        return raw
                    return pub
            if self._clock() >= deadline:
                return None
            self._sleep(0.25)

    def persist_snapshot(self, snapshot):
        """把原始快照落盘到 snapshots/<key>.json（独立 CLI 进程靠它读盘求解）。

        返回落盘路径；快照没有 key 时返回 None（不编造文件名）。
        """
        return persist_snapshot(snapshot, snapshots_dir=self.snapshots_dir)


def snapshot_disk_path(key, snapshots_dir=None):
    directory = snapshots_dir or DEFAULT_SNAPSHOTS_DIR
    return os.path.join(directory, "%s.json" % key)


def load_snapshot_from_disk(key, snapshots_dir=None):
    path = snapshot_disk_path(key, snapshots_dir=snapshots_dir)
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def persist_snapshot(snapshot, snapshots_dir=None):
    if not isinstance(snapshot, dict):
        return None
    key = snapshot.get("key") or snapshot.get("snapshot_key")
    if not isinstance(key, str) or not key:
        return None
    path = snapshot_disk_path(key, snapshots_dir=snapshots_dir)
    _atomic_write_json(path, snapshot)
    return path


def _structured_error(code, message, snapshot_key=None, extra=None):
    out = {"ok": False, "error_code": code, "error": message,
           "snapshot_key": snapshot_key, "candidates": [], "risk_flags": [],
           "disclaimer": DISCLAIMER}
    if extra:
        out.update(extra)
    return out


def _scene_and_mode(mode, arena_submode):
    """(mode, arena_submode) → (scene_name, canonical_mode)。

    mode="arena" 时按 arena_submode 分经典/传奇；mode="paiwei"/"ranked" 走排位赛；
    mode="other" 或空值时不强行指定（交给求解器按守阵来源反推），scene 返回 None。
    """
    m = str(mode or "").strip().lower()
    sub = str(arena_submode or "").strip().lower()
    if m in ("arena", "classic", "legend", "arena_classic", "arena_legend") or sub in ("classic", "legend"):
        if m == "classic" or sub == "classic" or m == "arena_classic":
            return "经典竞技场", "arena_classic"
        return "传奇竞技场", "arena_legend"
    if m in ("paiwei", "ranked", "rank", "pvp") or sub in ("paiwei", "ranked"):
        return "排位赛", "ranked"
    return None, None


def _opponent_of(snapshot):
    """快照 → solve_single 认的 opponent dict（{uid,name,cf,records[,defense_buff]}）。

    优先复用 aoqi_sim.arena.opponent_of(item)（同一套归一口径）；
    它不可用时手工拼同构 dict。records 必须是 {实例id: 记录} 对象形态。
    """
    snap = snapshot if isinstance(snapshot, dict) else {}
    item = snap.get("item") if isinstance(snap.get("item"), dict) else None
    if item is None:
        # 16_6_11 真实形态：对手在 message.p 本身（p.rival/p.r 仅作旧推断兜底）。
        _msg = snap.get("message") if isinstance(snap.get("message"), dict) else {}
        _pl = _msg.get("p") if isinstance(_msg.get("p"), dict) else {}
        _p16611, _top16611 = _16_6_11_context(snap)
        _rv = _p16611 if isinstance(_p16611, dict) else (_pl.get("rival") if isinstance(_pl.get("rival"), dict) else (
            _pl.get("r") if isinstance(_pl.get("r"), dict) else None))
        if _rv is not None:
            item = dict(_rv)
            # 对手精灵在 p.cl（list），归一成 arena.opponent_of 认的 pets 列表；
            # 顶层字符串 cl 绝不带入。uid/name 从 p 取，缺了再从顶层 rn/ruid 兜底。
            _cl = item.get("cl")
            if isinstance(_cl, list) and "pets" not in item:
                item["pets"] = [rec for rec in _cl if isinstance(rec, dict)]
            if "formation" not in item and isinstance(item.get("cf"), dict):
                item["formation"] = item["cf"]
            _top = _top16611 if isinstance(_top16611, dict) else {}
            if item.get("uid") is None:
                item["uid"] = _as_int(_top.get("ruid"))
            if not item.get("name") and isinstance(_top.get("rn"), str):
                item["name"] = _top.get("rn")
            if "bi" in _msg and "buff_id" not in item:
                item["buff_id"] = _msg.get("bi")
            elif isinstance(_top16611, dict) and "bi" in _top16611 and "buff_id" not in item:
                item["buff_id"] = _top16611.get("bi")
        elif isinstance(snap.get("rival"), dict):
            item = dict(snap["rival"])
    if item is None:
        # 落盘的原始快照若已是 opponent 形态（cf/records 齐），直接归一。
        if isinstance(snap.get("cf"), dict):
            raw_pets = snap.get("cl")
            if raw_pets is None:
                raw_pets = snap.get("pets")
            if raw_pets is None:
                raw_pets = snap.get("records")
            if isinstance(raw_pets, dict):
                pets_list = list(raw_pets.values())
            elif isinstance(raw_pets, list):
                pets_list = raw_pets
            else:
                pets_list = []
            item = {"uid": snap.get("uid"), "name": snap.get("name") or "",
                    "formation": snap.get("cf"),
                    "pets": pets_list}
            if "defense_buff" in snap and "buff_id" not in item:
                item["buff_id"] = snap.get("defense_buff")
        else:
            item = {"uid": snap.get("uid"), "name": snap.get("name") or "",
                    "formation": {}, "pets": []}
    try:
        from aoqi_sim.arena import opponent_of
        defend = dict(item)
        if isinstance(defend.get("pets"), dict):
            defend["pets"] = list(defend["pets"].values())
        # 排位防御之力：item 里有 buff_id 时 opponent_of 会带 defense_buff。
        if isinstance(snap.get("message"), dict) and "bi" in snap["message"] and "buff_id" not in defend:
            defend["buff_id"] = snap["message"].get("bi")
        return opponent_of(defend)
    except Exception:
        records = {}
        pets = item.get("pets") or item.get("records") or []
        if isinstance(pets, dict):
            pets = list(pets.values())
        for record in pets if isinstance(pets, list) else []:
            if isinstance(record, dict):
                inst = _as_int(record.get("id"))
                if inst is not None:
                    records[inst] = record
        formation = item.get("formation") if isinstance(item.get("formation"), dict) else {}
        cf = formation.get("cf") if isinstance(formation.get("cf"), dict) else formation
        return {"uid": _as_int(item.get("uid")), "name": item.get("name") or "",
                "cf": dict(cf) if isinstance(cf, dict) else {}, "records": records}


def _risk_flags_from_snapshot(summary, report):
    """风险透出：快照告警 + 求解报告告警/未建模，合并去重（不编造）。"""
    flags = []
    def _add(text):
        if isinstance(text, str) and text and text not in flags:
            flags.append(text)
    for w in summary.get("unmodeled_warnings") or []:
        _add(w)
    if isinstance(report, dict):
        for w in report.get("warnings") or []:
            _add(w)
        for w in report.get("redlines") or []:
            pass  # 红线声明走 disclaimer 字段，不进风险列表凑数。
        meta_note = report.get("affix_conflict_note")
        if isinstance(meta_note, str) and meta_note:
            _add(meta_note)
    return flags


def _candidates_of(report, top_k):
    """求解报告 recommendations/top → 标准候选列表（每项必带合法 AQ 代码才收）。"""
    rows = []
    if isinstance(report, dict):
        for key in ("recommendations", "top", "rows"):
            value = report.get(key)
            if isinstance(value, list) and value:
                rows = value
                break
    out = []
    for row in rows:
        if len(out) >= max(1, int(top_k or 0) or 3):
            break
        if not isinstance(row, dict):
            continue
        code = row.get("formation_code") or row.get("code")
        if not isinstance(code, str) or not code.strip():
            continue
        win = row.get("win_rate")
        lower = row.get("wilson_lower")
        upper = row.get("wilson_upper")
        out.append({
            "rank": (len(out) + 1) if row.get("rank") is None else row.get("rank"),
            "formation_code": code,
            "win_rate": (float(win) if isinstance(win, (int, float)) and not isinstance(win, bool) else None),
            "wilson_ci_95": [lower, upper] if (isinstance(lower, (int, float)) and isinstance(upper, (int, float))) else (lower if lower is not None else upper),
            "first_rate": row.get("first_side_rate"),
            "stability": row.get("robustness"),
            "solver_meta": {
                "source": row.get("source"),
                "stage": row.get("stage"),
                "rank_score": row.get("rank_score"),
                "avg_rounds": row.get("avg_rounds"),
                "errors": row.get("errors"),
                "unsupported_avg": row.get("unsupported_avg"),
                "lineup": row.get("lineup"),
            },
        })
    # rank 统一重排为 1..N 的展示顺序（求解器内部 rank 可能有跳号）。
    for i, cand in enumerate(out):
        cand["rank"] = i + 1
    return out


def _json_safe_opponent(opponent):
    """opponent dict → JSON 安全的守阵载荷（records dict 转 cl list，防整型键变字符串丢精灵）。"""
    if not isinstance(opponent, dict):
        return {}
    payload = {
        "uid": opponent.get("uid"),
        "name": opponent.get("name") or "",
        "cf": opponent.get("cf") if isinstance(opponent.get("cf"), dict) else {},
    }
    if "defense_buff" in opponent:
        payload["defense_buff"] = opponent.get("defense_buff")
    cl = opponent.get("cl")
    if isinstance(cl, list):
        payload["cl"] = cl
    else:
        records = opponent.get("records")
        if isinstance(records, dict):
            payload["cl"] = list(records.values())
        elif isinstance(records, list):
            payload["cl"] = records
        else:
            payload["cl"] = []
    return payload


def _solve_via_subprocess(opponent, scene_name, canonical_mode, budget, top_k,
                         roster_path, timeout_sec=900):
    """子进程兜底：当前解释器缺 pymoo/ortools 时，换求解虚拟环境跑 tools/solve_pvp.py。

    把 opponent 写成临时 JSON（output/maa_agent 下，不落 C 盘），用
    --opponent-json + --scene + --preset + --json-out + --no-experience-log 调用，
    读回结构化报告。找不到求解环境或进程失败 → 抛 RuntimeError（上层转结构化错误）。
    """
    py = _resolve_solver_python()
    if not py:
        raise RuntimeError("当前解释器没有求解依赖，且未找到求解虚拟环境：%r" % (DEFAULT_SOLVER_PYTHON_CANDIDATES,))
    tool = os.path.join(REPO_ROOT, "tools", "solve_pvp.py")
    tmp_dir = os.path.join(REPO_ROOT, "output", "maa_agent", "solver_tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    stamp = "%d-%d" % (int(time.time()), os.getpid())
    opp_path = os.path.join(tmp_dir, "opp-%s.json" % stamp)
    out_path = os.path.join(tmp_dir, "report-%s.json" % stamp)
    try:
        with open(opp_path, "w", encoding="utf-8") as stream:
            json.dump(_json_safe_opponent(opponent), stream, ensure_ascii=False)
        preset = "fast" if budget == "instant" else budget
        cmd = [py, tool, "--opponent-json", opp_path, "--preset", preset,
               "--top", str(max(1, int(top_k or 3))), "--json-out", out_path,
               "--no-experience-log", "-j", "8", "--quiet"]
        if scene_name:
            cmd += ["--scene", scene_name]
        if canonical_mode:
            cmd += ["--mode", canonical_mode]
        if roster_path:
            cmd += ["--roster", roster_path]
        if budget == "instant":
            cmd += ["--pop-size", str(INSTANT_OVERRIDES["pop_size"]),
                    "--n-gen", str(INSTANT_OVERRIDES["n_gen"]),
                    "--max-sim-calls", str(INSTANT_OVERRIDES["max_sim_calls"])]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_sec)
        if not os.path.exists(out_path):
            tail = ((proc.stderr or "") + (proc.stdout or ""))[-1500:]
            raise RuntimeError("求解子进程未产出报告（退出码 %r）：%s" % (proc.returncode, tail))
        with open(out_path, encoding="utf-8") as stream:
            report = json.load(stream)
        return report if isinstance(report, dict) else {}
    finally:
        for path in (opp_path, out_path):
            try:
                if os.path.exists(path):
                    os.unlink(path)
            except Exception:
                pass


def solve_counter(snapshot, *, mode="arena", arena_submode="legend", budget="fast",
                  top_k=3, counter_cache=None, roster_path=None, solver_fn=None,
                  program_dir=None, timeout_sec=900):
    """对单个守阵快照算破阵：查克制缓存 → 复用 solve_single → 标准候选字典。

    - snapshot 可以是 LiveWatcher 原始快照、落盘快照 JSON、或 opponent dict；
    - budget 三档：instant（先查缓存，未命中用最小合法预算）、fast、standard；
    - solver_fn 可注入（单测假求解器）；缺省时先同进程调 solve_single，
      依赖不全时自动转子进程兜底；
    - 无合法候选/环境缺失一律返回结构化错误（ok=False + error_code），不编造胜率。
    """
    budget_key = str(budget or "fast").strip().lower()
    if budget_key not in BUDGETS:
        return _structured_error(ERR_SOLVER_FAILED,
                               "未知预算档位 %r（可用：instant/fast/standard）" % budget,
                               extra={"budget": budget_key})
    if not isinstance(snapshot, dict) or not snapshot:
        return _structured_error(ERR_SNAPSHOT_NOT_FOUND,
                               "守阵快照为空：请先在竞技场点开「查看」抓到守阵，或确认 snapshot_key 对应的落盘文件存在",
                               extra={"budget": budget_key})
    summary = summarize_snapshot(snapshot)
    snapshot_key = summary.get("snapshot_key")
    fingerprint = defender_fingerprint(snapshot)
    scene_name, canonical_mode = _scene_and_mode(mode, arena_submode)
    cache_obj = counter_cache if counter_cache is not None else CounterCache()
    # instant 档先查克制缓存：命中直接返回（标记 cache_hit），不重复烧仿真预算。
    if budget_key == "instant":
        try:
            hit, _kind = cache_obj.get_dual(snapshot, exact_key=fingerprint) if hasattr(cache_obj, "get_dual") else (cache_obj.get(fingerprint), None)
        except Exception:
            hit, _kind = None, None
        if isinstance(hit, dict) and hit.get("candidates"):
            cached = dict(hit)
            cached.setdefault("snapshot_key", snapshot_key)
            cached["budget"] = budget_key
            cached.setdefault("mode", mode)
            cached.setdefault("arena_submode", arena_submode)
            cached.setdefault("disclaimer", DISCLAIMER)
            cached.setdefault("risk_flags", [])
            cached["ok"] = True
            cached["cache_hit"] = True
            cached["cache_match_kind"] = _kind or cached.get("cache_match_kind") or "exact"
            cached.setdefault("opponent_summary", summary)
            cached.setdefault("scene", scene_name)
            cached.setdefault("solver_meta", {})
            return cached
    opponent = _opponent_of(snapshot)
    report = None
    solve_error = None
    if callable(solver_fn):
        try:
            report = solver_fn(opponent, scene_name=scene_name, mode=canonical_mode,
                               budget=budget_key, top_k=top_k)
        except Exception as exc:
            solve_error = "%s: %s" % (type(exc).__name__, exc)
    else:
        report, solve_error = _run_solver_inprocess(
            opponent, scene_name, canonical_mode, budget_key, top_k,
            roster_path=roster_path, program_dir=program_dir, timeout_sec=timeout_sec)
    if report is None:
        code = ERR_SOLVER_UNAVAILABLE if solve_error and "缺少" in solve_error else ERR_SOLVER_FAILED
        return _structured_error(code, solve_error or "求解器没有返回报告",
                               snapshot_key=snapshot_key,
                               extra={"budget": budget_key, "mode": mode,
                                      "arena_submode": arena_submode,
                                      "opponent_summary": summary})
    candidates = _candidates_of(report, top_k)
    risk_flags = _risk_flags_from_snapshot(summary, report)
    # 求解器没搜出任何合法候选（ok=False 或空表）时如实报错，绝不拿空表冒充成功。
    if not candidates:
        return _structured_error(ERR_NO_CANDIDATES,
                               "本次求解没有搜出合法破阵候选（请换对手或提高预算档位 standard 重试）",
                               snapshot_key=snapshot_key,
                               extra={"budget": budget_key, "mode": mode,
                                      "arena_submode": arena_submode,
                                      "opponent_summary": summary,
                                      "risk_flags": risk_flags,
                                      "solver_ok": bool(report.get("ok")) if isinstance(report, dict) else None})
    result = {
        "ok": True,
        "snapshot_key": snapshot_key,
        "opponent_summary": summary,
        "budget": budget_key,
        "mode": mode,
        "arena_submode": arena_submode,
        "scene": (report.get("scene") if isinstance(report, dict) else None) or scene_name,
        "candidates": candidates,
        "risk_flags": risk_flags,
        "disclaimer": DISCLAIMER,
        "cache_hit": False,
        "solver_meta": {
            "backend": ((report.get("evaluation") or {}).get("solver_backend")
                        if isinstance(report, dict) else None),
            "preset": ((report.get("evaluation") or {}).get("preset")
                       if isinstance(report, dict) else None),
            "sim_calls": ((report.get("evaluation") or {}).get("sim_calls")
                          if isinstance(report, dict) else None),
            "seconds": report.get("seconds") if isinstance(report, dict) else None,
        },
    }
    # non-fatal：克制缓存写失败只记风险标记，不把已算出的结果弄丢。
    try:
        cache_obj.put(fingerprint, {
            "snapshot_key": snapshot_key, "mode": mode,
            "arena_submode": arena_submode, "budget": budget_key,
            "candidates": candidates, "risk_flags": risk_flags,
            "disclaimer": DISCLAIMER,
            "structural_fingerprint": structural_fingerprint(snapshot, mode=mode),
        })
    except Exception as exc:
        result["risk_flags"] = list(result["risk_flags"]) + [
            "克制缓存落盘失败（不影响本次结果）：%s" % exc]
    return result


def _run_solver_inprocess(opponent, scene_name, canonical_mode, budget_key, top_k,
                          roster_path=None, program_dir=None, timeout_sec=900):
    """同进程调 solve_single；依赖不全自动转子进程兜底。返回 (report, error)。"""
    try:
        from aoqi_sim.solver import dependency_report
        from aoqi_sim.solver.runner import solve_single
    except Exception as exc:
        try:
            return _solve_via_subprocess(opponent, scene_name, canonical_mode, budget_key,
                                         top_k, roster_path, timeout_sec=timeout_sec), None
        except Exception as exc2:
            return None, "求解器不可用（%s）；子进程兜底也失败：%s" % (exc, exc2)
    try:
        info = dependency_report()
    except Exception:
        info = {}
    if not (info.get("pymoo") and info.get("ortools")):
        try:
            return _solve_via_subprocess(opponent, scene_name, canonical_mode, budget_key,
                                         top_k, roster_path, timeout_sec=timeout_sec), None
        except Exception as exc:
            hint = ""
            try:
                from aoqi_sim.solver import install_hint
                hint = install_hint() or ""
            except Exception:
                hint = ""
            return None, ("求解器环境缺失（当前解释器 %s 缺 pymoo/ortools），子进程兜底失败：%s。%s"
                          % (sys.executable, exc, hint))
    kwargs = {
        "opponent": opponent, "scene_name": scene_name, "mode": canonical_mode,
        "preset": "fast" if budget_key == "instant" else budget_key,
        "top": max(1, int(top_k or 3)),
        "workers": 8 if budget_key == "instant" else None,
        "program_dir": program_dir or REPO_ROOT,
        "roster_path": roster_path or DEFAULT_ROSTER_PATH,
        "offline": True,
    }
    kwargs = {k: v for k, v in kwargs.items() if v is not None}
    if budget_key == "instant":
        kwargs.update(INSTANT_OVERRIDES)
        kwargs["holdout_seeds"] = 0
    try:
        report = solve_single(**kwargs)
        return report if isinstance(report, dict) else {}, None
    except Exception as exc:
        return None, "%s: %s" % (type(exc).__name__, exc)


def solve_paiwei_timed(snapshot, *, deadline_sec=12.0, top_k=3, counter_cache=None,
                       fallback_store=None, solver_fn=None, roster_path=None,
                       program_dir=None, clock_fn=None, mode='paiwei'):
    '排位限时快算：L1 缓存(<50ms) -> L2 快速评估 -> L3 保底阵（局内读秒期绝不走 LLM）。'
    _clock = clock_fn if callable(clock_fn) else time.time
    started = _clock()
    try:
        total = max(0.0, float(deadline_sec))
    except (TypeError, ValueError):
        total = 12.0
    summary = summarize_snapshot(snapshot) if isinstance(snapshot, dict) else {}
    cache_obj = counter_cache if counter_cache is not None else CounterCache()
    sfp = structural_fingerprint(snapshot, mode=mode) if isinstance(snapshot, dict) else None
    base = {'snapshot_key': summary.get('snapshot_key'), 'tier': None,
            'cache_hit': False, 'cache_match_kind': None,
            'structural_fingerprint': sfp, 'opponent_summary': summary,
            'disclaimer': DISCLAIMER, 'risk_flags': [], 'candidates': [],
            'deadline_sec': total}
    hit, kind = None, None
    try:
        if hasattr(cache_obj, 'get_dual'):
            hit, kind = cache_obj.get_dual(snapshot)
        if hit is None and hasattr(cache_obj, 'find_by_structural') and sfp:
            hit = cache_obj.find_by_structural(sfp)
            kind = 'structural' if hit else None
    except Exception:
        hit, kind = None, None
    if isinstance(hit, dict) and hit.get('candidates'):
        out = dict(base)
        out.update({'ok': True, 'tier': 'L1_cache', 'cache_hit': True,
                    'cache_match_kind': kind or hit.get('cache_match_kind') or 'exact',
                    'candidates': hit.get('candidates') or [],
                    'risk_flags': list(hit.get('risk_flags') or []),
                    'scene': hit.get('scene') or '排位赛', 'budget': 'instant',
                    'mode': mode})
        out['elapsed_sec'] = round(max(0.0, _clock() - started), 4)
        for w in summary.get('unmodeled_warnings') or []:
            if w not in out['risk_flags']:
                out['risk_flags'].append(w)
        return out
    remaining = total - (_clock() - started)
    l2_error = None
    if remaining >= 8.0:
        timeout_sec = max(remaining - 2.0, 1.0)
        try:
            res = solve_counter(snapshot, mode=mode, budget='instant', top_k=top_k,
                                counter_cache=cache_obj, roster_path=roster_path,
                                solver_fn=solver_fn, program_dir=program_dir,
                                timeout_sec=timeout_sec)
        except Exception as exc:
            res, l2_error = None, '%s: %s' % (type(exc).__name__, exc)
        if isinstance(res, dict) and res.get('ok') and res.get('candidates'):
            out = dict(res)
            out['tier'] = 'L2_fast_solve'
            out['cache_hit'] = False
            out['structural_fingerprint'] = sfp
            out['elapsed_sec'] = round(max(0.0, _clock() - started), 4)
            flags = list(out.get('risk_flags') or [])
            for w in summary.get('unmodeled_warnings') or []:
                if w not in flags:
                    flags.append(w)
            out['risk_flags'] = flags
            return out
        l2_error = l2_error or (res.get('error') if isinstance(res, dict) else 'L2 无候选')
    else:
        l2_error = '剩余时间 %.2fs < 8.0s，跳过 L2 快速评估' % remaining
    picked = None
    if fallback_store is not None:
        try:
            picked = fallback_store.pick('paiwei')
        except Exception as exc:
            l2_error = (l2_error or '') + ('；保底阵挑选失败：%s' % exc)
    if isinstance(picked, dict) and picked.get('formation_code'):
        out = dict(base)
        flags = ['使用 L3 保底阵，未针对本场对手精算']
        if l2_error:
            flags.append('L3 回退原因：%s' % l2_error)
        for w in summary.get('unmodeled_warnings') or []:
            if w not in flags:
                flags.append(w)
        out.update({'ok': True, 'tier': 'L3_fallback', 'budget': 'instant',
                    'mode': mode, 'scene': '排位赛', 'risk_flags': flags,
                    'fallback': {'formation_code': picked.get('formation_code'),
                                 'source': picked.get('source'),
                                 'wilson_lower': picked.get('wilson_lower')},
                    'candidates': [{'rank': 1, 'formation_code': picked.get('formation_code'),
                                    'win_rate': picked.get('win_rate'),
                                    'wilson_ci_95': [picked.get('wilson_lower'), picked.get('wilson_upper')],
                                    'stability': picked.get('stability'),
                                    'solver_meta': {'source': 'L3_fallback'}}]})
        out['elapsed_sec'] = round(max(0.0, _clock() - started), 4)
        return out
    out = dict(base)
    out.update({'ok': False, 'tier': None, 'error_code': 'deadline_no_fallback',
                'error': '限时内无 L1 缓存、无 L2 快速结果且无 L3 保底阵（%s）' % (l2_error or '未知'),
                'risk_flags': list(summary.get('unmodeled_warnings') or [])})
    out['elapsed_sec'] = round(max(0.0, _clock() - started), 4)
    return out


__all__ = [
    "BUDGETS", "CounterCache", "DEFAULT_COUNTER_CACHE_PATH",
    "DEFAULT_ROSTER_PATH", "DEFAULT_SNAPSHOTS_DIR", "DISCLAIMER",
    "ERR_NO_CANDIDATES", "ERR_SNAPSHOT_NOT_FOUND", "ERR_SOLVER_FAILED",
    "ERR_SOLVER_UNAVAILABLE", "INSTANT_OVERRIDES", "LiveSession",
    "check_code_in_backpack", "defender_fingerprint", "load_snapshot_from_disk", "persist_snapshot",
    "race_ids_of_snapshot", "roster_status", "snapshot_disk_path",
    "solve_counter", "solve_paiwei_timed", "structural_fingerprint", "summarize_snapshot",
]
