"""战报重放查看器与试用模拟器的 HTTP 层：只读接口转给 webdata，静态文件来自 web/。只监听 127.0.0.1。

模拟接口（`/api/catalog`、`/api/simulate` 等）由 `SimContext` 提供官方资源：第一次用到时加载并常驻，
加载失败只影响模拟接口（503），查看器不受影响。
"""
import json
import mimetypes
import os
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from aoqi_client.formation_code import FormationCodeError, decode, encode
from aoqi_client.gamemsg import MessageError
from aoqi_client.panel import PanelError, template_key
from aoqi_client.pcap import PcapError
from aoqi_client.summon import base_race

from . import webdata
from .lineup import PVP_SCENES, SCENE_LINEUPS, WHITEBOARD_RACE, LineupError, lineup_from_opponent
from .webdata import WebDataError

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png"}
POST_LIMIT = 1024 * 1024                          # POST 请求体上限（规格第四节）
TRIAL_SCENE = "精灵试用"
ENCODED_NOTE = "导出代码待游戏验证"


class NotFound(Exception):
    pass


class SimUnavailable(Exception):
    """模拟资源（官方 SWF、插件库等）不可用，对应 HTTP 503。"""


class SimContext(object):
    """试用模拟器的常驻资源：第一次用到时加载，之后复用；加载失败不影响查看器接口。"""

    def __init__(self, program_dir, cache_dir, game_port=8001, loader=None):
        self.program_dir, self.cache_dir, self.game_port = program_dir, cache_dir, game_port
        self._loader = loader or self._default_loader
        self._lock = threading.Lock()
        self._loaded = None
        self._plugins = self._presets = self._pairs = None
        self.summon_warning = None

    def _default_loader(self):
        from aoqi_client.resources import Downloader, fetch_all

        from .sources import KEYS, load_sources
        files = fetch_all(Downloader(self.cache_dir), keys=KEYS).files
        return load_sources(files), files

    def _load(self):
        with self._lock:
            if self._loaded is None:
                try:
                    self._loaded = self._loader()
                except Exception as e:
                    raise SimUnavailable("模拟资源加载失败（需要能访问官方资源或已有缓存）：%s" % e)
            return self._loaded

    def src(self):
        return self._load()[0]

    def files(self):
        return self._load()[1]

    def plugins(self):
        if self._plugins is None:
            from .plugins import PluginError, load_dir
            try:
                self._plugins = load_dir(os.path.join(self.program_dir, "plugins"))
            except PluginError as e:
                raise SimUnavailable("插件库加载失败（plugins/ 目录）：%s" % e)
        return self._plugins

    def presets(self):
        if self._presets is None:
            from .presets import PresetError, load_presets
            try:
                self._presets = load_presets(os.path.join(self.program_dir, "presets"))
            except PresetError as e:
                raise SimUnavailable("场景预设加载失败（presets/ 目录）：%s" % e)
        return self._presets

    def handler_races(self):
        from .handlers import load_handlers
        return set(load_handlers())

    def atlas(self):
        from aoqi_client.summon import build_atlas, load_power_coeffs
        swf = (self.files() or {}).get("petdataservice")
        if swf is None:
            raise SimUnavailable("召唤表不可用（缺少 petdataservice）")
        return build_atlas(load_power_coeffs(swf), self.src()["dictionary"])

    def summon_pairs(self):
        """{(主本体, 契约本体)}；召唤表不可用时返回 None（跳过契约合法性检查）并记一次警告。"""
        if self._pairs is None:
            try:
                self._pairs = {(m, c) for m, row in self.atlas()["summoners"].items() for c in row}
            except Exception as e:
                self._pairs = False
                self.summon_warning = "召唤表不可用，跳过契约合法性检查：%s" % e
        return self._pairs or None


def _skill_no(pet, field):
    """图鉴里的技能号：取不到或为 0 时返回 None（前端下拉用「不指定」表示）。"""
    try:
        value = int(pet.get(field) or 0)
    except (TypeError, ValueError):
        return None
    return value or None


def _catalog(sim):
    """图鉴里全部 [灵初] 记录（含白板），按 raceId 升序。"""
    src = sim.src()
    configs = (src.get("ideals") or {}).get("PET_CONFIGS") or {}
    dictionary = src.get("dictionary") or {}
    pets = []
    for key, pet in dictionary.items():
        name = pet.get("orgName") or ""
        if not name.startswith("[灵初]"):
            continue
        race = int(key)
        pets.append({"race_id": race, "base_race_id": int(pet.get("groupRaceId") or 0) or race, "name": name,
                     "element": pet.get("attributes"), "job": pet.get("job"), "sex": pet.get("sex"),
                     "has_template5": template_key(race, dictionary) in configs,
                     "is_whiteboard": race == WHITEBOARD_RACE,
                     "psychic_skill": _skill_no(pet, "psychicsSkillNo"),
                     "hero_skill": _skill_no(pet, "heroSkillNo")})
    pets.sort(key=lambda p: p["race_id"])
    return {"pets": pets}


def _scene_list(sim):
    """场景列表：精灵试用 + 预设里存在的 PVP 场景（与 lineup 的场景校验一致）。"""
    presets = sim.presets() or {}
    scenes = [{"name": TRIAL_SCENE, "lineup": SCENE_LINEUPS[TRIAL_SCENE],
               "plugins": {"0": [], "1": []}}]
    for name in PVP_SCENES:
        preset = presets.get(name)
        if preset is None:
            continue
        scene = preset.get("scene") or {}
        plugins = scene.get("plugins") or {}
        scenes.append({"name": name, "lineup": scene.get("lineup") or SCENE_LINEUPS.get(name),
                       "plugins": {"0": list(plugins.get("0") or []), "1": list(plugins.get("1") or [])}})
    return {"scenes": scenes}


def _plugin_list(sim, kind):
    """可增减的插件列表：kind=养成 → 星神/星灵/元魂，kind=场景 → 场景插件。"""
    prefixes = {"养成": ("星神:", "星灵:", "元魂:"), "场景": ("场景:",)}.get(kind)
    if prefixes is None:
        raise WebDataError("kind 只能是 养成 或 场景：%s" % kind)
    plugins = sim.plugins() or {}
    items = [{"id": pid, "name": plugin.get("name"), "status": plugin.get("status")}
             for pid, plugin in plugins.items() if pid.startswith(prefixes)]
    items.sort(key=lambda item: item["id"])
    return {"plugins": items}


def _hero_skills(sim):
    """图鉴灵初记录里非 0 的英雄技，去重后按技能号升序。"""
    src = sim.src()
    skills = src.get("skills") or {}
    ids = []
    for pet in (src.get("dictionary") or {}).values():
        if not (pet.get("orgName") or "").startswith("[灵初]"):
            continue
        try:
            sid = int(pet.get("heroSkillNo") or 0)
        except (TypeError, ValueError):
            continue
        if sid and sid not in ids:
            ids.append(sid)
    out = []
    for sid in sorted(ids):
        item = skills.get(str(sid)) or {}
        out.append({"id": sid, "name": item.get("name") or "未知", "desc": item.get("desc") or ""})
    return {"skills": out}


def _element_skills(sim):
    """元能技与赋能技选项；modeled=false 表示只建模了一部分。"""
    from .inputs import ELEMENT_EMPOWERMENT_SKILLS, ELEMENT_SKILLS
    src = sim.src()
    skills = src.get("skills") or {}
    out = []
    for sid in sorted(set(ELEMENT_SKILLS) | set(ELEMENT_EMPOWERMENT_SKILLS)):
        skill = ELEMENT_SKILLS.get(sid) or {}
        item = skills.get(str(sid)) or {}
        modeled = (sid in ELEMENT_SKILLS and not skill.get("unmodeled")) or sid in ELEMENT_EMPOWERMENT_SKILLS
        out.append({"id": sid, "name": item.get("name") or skill.get("name") or "未知", "modeled": bool(modeled)})
    return {"skills": out}


def _summon(sim, owner):
    """该本体允许的契约精灵（读召唤表）。"""
    src = sim.src()
    try:
        owner_id = int(owner)
    except (TypeError, ValueError):
        raise WebDataError("owner 应为 raceId 整数：%s" % owner)
    from aoqi_client.summon import base_race
    owner_id = base_race(owner_id, src.get("dictionary") or {})
    dictionary = src.get("dictionary") or {}
    row = (sim.atlas().get("summoners") or {}).get(owner_id) or {}
    contracts = []
    for race, coeff in sorted(row.items()):
        pet = dictionary.get(str(race)) or {}
        contracts.append({"race_id": race, "name": pet.get("orgName") or "", "coeff": coeff})
    return {"owner": owner_id, "contracts": contracts}


def _unit_preview(sim, race):
    """模板 5 面板与自动装配的养成插件（布阵器设置面板用）；没有模板 5 → 404。"""
    src = sim.src()
    try:
        race_id = int(race)
    except (TypeError, ValueError):
        raise WebDataError("race_id 应为 raceId 整数：%s" % race)
    from .progression_plugins import progression_items
    from .sources import template_panel
    template = template_panel(src, race_id, 5, wildcard_converted=False)
    if template.get("panel") is None:
        raise NotFound("raceId %s 没有养成模板 5" % race_id)
    items, unmodeled, warnings = progression_items(template.get("codes"), src.get("cfg"), sim.plugins())
    return {"race_id": race_id, "panel": template["panel"], "template_key": template["template_key"],
            "plugins": [item.get("id") if isinstance(item, dict) else item for item in items],
            "unmodeled": unmodeled, "warnings": warnings}


def _roster_file(sim):
    """读取背包导出原始 JSON；没有文件时提示先运行 roster_main.py。"""
    path = os.path.join(sim.program_dir, "output", "roster.json")
    if not os.path.isfile(path):
        raise NotFound("找不到背包导出，请先运行 roster_main.py 导出背包")
    try:
        with open(path, encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (OSError, ValueError) as e:
        raise WebDataError("背包导出读取失败：%s" % e)
    if not isinstance(data, dict):
        raise WebDataError("背包导出应为对象：%s" % path)
    return data


def _roster(sim):
    """背包精灵摘要（实例 ID、本体、名称、战斗力）。"""
    pets = []
    for pet in _roster_file(sim).get("pets") or []:
        pets.append({"instance_id": pet.get("instance_id"), "race_id": pet.get("race_id"),
                     "name": pet.get("name"), "power_max": pet.get("power_max") or pet.get("power")})
    return {"pets": pets}


def _captures(sim):
    """capture/ 下的抓包文件，按修改时间倒序。"""
    directory = os.path.join(sim.program_dir, "capture")
    files = []
    if os.path.isdir(directory):
        for name in os.listdir(directory):
            if not name.endswith(".pcapng"):
                continue
            full = os.path.join(directory, name)
            if not os.path.isfile(full):
                continue
            info = os.stat(full)
            files.append({"name": name, "size": info.st_size, "mtime": int(info.st_mtime)})
    files.sort(key=lambda item: (-item["mtime"], item["name"]))
    return {"files": files}


def _opponent_messages(sim, name, port):
    """按接口规则定位并解析抓包里的对手消息，返回 {uid: 对手}。"""
    if not name or "/" in name or "\\" in name or not name.endswith(".pcapng"):
        raise WebDataError("抓包文件名不合法：%s" % name)
    path = os.path.join(sim.program_dir, "capture", name)
    if not os.path.isfile(path):
        raise NotFound("找不到抓包：%s" % name)
    if port in (None, ""):
        game_port = sim.game_port
    else:
        try:
            game_port = int(port)
        except (TypeError, ValueError):
            raise WebDataError("port 应为整数：%s" % port)
    from .opponents import opponents_from_pcap
    try:
        found = opponents_from_pcap(path, game_port)
    except (PcapError, MessageError, ValueError) as e:
        raise WebDataError("抓包无法解析：%s" % e)
    if not found:
        raise NotFound("抓包中没有对手阵容（16_24_F/16_6_11）")
    return found


def _opponents(sim, name, port):
    """解析抓包里的对手阵容消息，返回只读的 formation 表示。"""
    out = []
    for uid, opp in _opponent_messages(sim, name, port).items():
        formation, _units, _p, extra, warnings = lineup_from_opponent(sim.src(), opp)
        out.append({"uid": uid, "name": opp.get("name"), "formation": formation, "extra": extra,
                    "warnings": warnings, "names": _formation_names(sim.src(), formation)})
    return {"opponents": out}


def _formation_names(src, formation):
    """阵容里各 raceId 的图鉴名称（对手常用皮肤记录，前端的灵初图鉴里查不到）。"""
    dictionary = src.get("dictionary") or {}
    names = {}
    for entry in (formation or {}).get("ps") or []:
        for race in (entry.get("r"), (entry.get("a") or {}).get("r")):
            pet = dictionary.get(str(race)) if race is not None else None
            if pet and pet.get("orgName"):
                names[str(race)] = pet["orgName"]
    return names


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write_json(path, data):
    """先写临时文件再替换，避免中断时留下半个文件。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, default=str)
    os.replace(tmp, path)


def _run_dir(root, name):
    """运行目录：sim/web/runs/<名>，同名已存在时加 -2、-3…（必须落在 root 内）。"""
    rel = "sim/web/runs/%s" % name
    path = webdata.resolve(root, rel)
    counter = 2
    while os.path.exists(path):
        rel = "sim/web/runs/%s-%d" % (name, counter)
        path = webdata.resolve(root, rel)
        counter += 1
    return rel, path


def _battle_row(result, seed):
    """一场的运行结果 → 落盘的 battle-<i>.json。"""
    if result is None:
        return None
    return {"seed": seed, "winner": result.get("winner"), "reason": result.get("reason"),
            "rounds": result.get("rounds"), "log": result.get("log") or [],
            "unsupported": result.get("unsupported") or [], "final": result.get("final") or {}}


def _simulate(sim, root, body):
    """POST /api/simulate：构建输入、批量运行、逐场与汇总落盘，返回规格第三节的结果结构。"""
    from .batch import run_batch
    from .lineup import trial_input
    n = body.get("n", 10)
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 200:
        raise WebDataError("n 应为 1–200 的整数")
    seed = body.get("seed")
    if seed is None:
        seed = int(time.time())
    elif isinstance(seed, bool) or not isinstance(seed, int):
        raise WebDataError("seed 应为整数或 null")
    scene_name = body.get("scene")
    if not isinstance(scene_name, str) or not scene_name:
        raise WebDataError("缺少场景 scene")
    plugins = sim.plugins()
    enemy_formation = None
    if scene_name == TRIAL_SCENE:
        left, right = body.get("left"), body.get("right")
        if not isinstance(left, dict) or not isinstance(right, dict):
            raise WebDataError("精灵试用需要 left 与 right 两方阵容")
        pairs = sim.summon_pairs()
        inp, warnings = trial_input(sim.src(), left, right, scene_name, sim.presets(), plugins,
                                    sim.handler_races(), pairs)
        if sim.summon_warning and sim.summon_warning not in warnings:
            warnings.append(sim.summon_warning)     # 召唤表不可用时契约合法性检查被跳过
    else:
        inp, warnings, enemy_formation = _pvp_simulate(sim, body, scene_name, plugins)
    rel, run_dir = _run_dir(root, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(run_dir, exist_ok=True)
    _write_json(os.path.join(run_dir, "input.json"), inp)

    def on_battle(i, result, error):
        row = _battle_row(result, seed + i)
        _write_json(os.path.join(run_dir, "battle-%d.json" % i),
                    row if row is not None else {"error": error, "seed": seed + i})

    out = run_batch(inp, plugins, n, seed, on_battle=on_battle)
    data = {"run": rel, "scene": scene_name, "n": n, "seed": seed,
            "summary": out["summary"], "units": out["units"], "battles": out["battles"],
            "warnings": warnings}
    if enemy_formation is not None:
        data["enemy_formation"] = enemy_formation
    _write_json(os.path.join(run_dir, "summary.json"), data)
    return data


def _pvp_simulate(sim, body, scene_name, plugins):
    """PVP：left.pvp = {code, instance_choice?}、right.pvp = {pcap, uid, port?}。"""
    from .lineup import pvp_input
    left, right = body.get("left"), body.get("right")
    if not isinstance(left, dict) or not isinstance(right, dict):
        raise WebDataError("PVP 需要 left 与 right 两方阵容")
    left_pvp = left.get("pvp") if isinstance(left.get("pvp"), dict) else {}
    right_pvp = right.get("pvp") if isinstance(right.get("pvp"), dict) else {}
    code = left_pvp.get("code")
    if not isinstance(code, str) or not code.strip():
        raise WebDataError("PVP 我方需要阵型代码 left.pvp.code")
    pcap = right_pvp.get("pcap")
    if not isinstance(pcap, str) or not pcap:
        raise WebDataError("PVP 敌方需要抓包文件名 right.pvp.pcap")
    uid = right_pvp.get("uid")
    if isinstance(uid, bool) or not isinstance(uid, int):
        raise WebDataError("PVP 敌方需要对手 UID right.pvp.uid")
    roster = _roster_file(sim)
    found = _opponent_messages(sim, pcap, right_pvp.get("port"))
    opponent = found.get(uid)
    if opponent is None:
        raise NotFound("抓包中没有该对手：%s" % uid)
    inp, warnings, formation = pvp_input(sim.src(), code, roster, opponent, scene_name, sim.presets(),
                                         plugins, left_pvp.get("instance_choice"), sim.handler_races())
    return inp, warnings, formation


def _sim_battle(sim, root, run, index):
    """GET /api/sim-battle：读某场运行的回放数据（units 字段同查看器 /api/replay）。"""
    if sim is None:
        raise SimUnavailable("服务未启用模拟功能")
    if not isinstance(run, str) or not run.startswith("sim/web/runs/"):
        raise WebDataError("run 必须是 sim/web/runs/ 下的相对路径：%s" % run)
    try:
        number = int(index)
    except (TypeError, ValueError):
        raise WebDataError("i 应为场次序号整数：%s" % index)
    run_dir = webdata.resolve(root, run)
    path = os.path.join(run_dir, "battle-%d.json" % number)
    if not os.path.isfile(path):
        raise NotFound("找不到运行场次：%s/%d" % (run, number))
    try:
        data = _read_json(path)
    except (OSError, ValueError) as e:
        raise WebDataError("场次文件读取失败：%s" % e)
    if data.get("error") is not None:
        raise NotFound("该场运行失败：%s" % data["error"])
    units = []
    input_path = os.path.join(run_dir, "input.json")
    if os.path.isfile(input_path):
        try:
            raw = _read_json(input_path).get("units") or []
        except (OSError, ValueError, AttributeError):
            raw = []
        for unit in raw:
            item = {key: unit.get(key) for key in webdata.UNIT_FIELDS}
            item["max_hp"] = _unit_max_hp(unit)
            units.append(item)
    # 伴生单位（异灵、克隆体）运行中才生成，不在输入里：按「伴生」事件补上格子与名称，九宫格才能放到对应格
    known = {u["uid"]: u for u in units}
    for e in data.get("log") or []:
        uid = e.get("unit")
        if e.get("type") != "伴生" or not uid or uid in known:
            continue
        owner = known.get(e.get("owner")) or {}
        item = {key: None for key in webdata.UNIT_FIELDS}
        item.update({"uid": uid, "team": int(str(uid).split(":")[0]), "race_id": e.get("race_id"),
                     "slot": e.get("slot"), "tags": ["伴生"],
                     "name": "%s（%s）" % (owner.get("name") or e.get("owner"), e.get("kind") or "伴生"),
                     "relation": {"kind": e.get("kind"), "owner": e.get("owner")},
                     "max_hp": owner.get("max_hp")})
        units.append(item)
        known[uid] = item
    return {"units": units, "log": data.get("log") or [], "winner": data.get("winner"),
            "reason": data.get("reason"), "unsupported": data.get("unsupported") or []}


def _unit_max_hp(unit):
    """回放九宫格用的生命上限：面板生命优先，白板等面板记 0 时退回开战生命上限。"""
    panel = unit.get("panel") or {}
    hp = panel.get("生命")
    if not hp:
        hp = (unit.get("initial") or {}).get("max_hp")
    return hp


def _sim_summary(root, run):
    """GET /api/sim-summary：读某次运行的 summary.json（即 /api/simulate 的返回体）。"""
    if not isinstance(run, str) or not run.startswith("sim/web/runs/"):
        raise WebDataError("run 必须是 sim/web/runs/ 下的相对路径：%s" % run)
    path = os.path.join(webdata.resolve(root, run), "summary.json")
    if not os.path.isfile(path):
        raise NotFound("找不到运行结果：%s" % run)
    try:
        return _read_json(path)
    except (OSError, ValueError) as e:
        raise WebDataError("运行结果读取失败：%s" % e)


def _sim_runs(root):
    """历次模拟运行（读各运行的 summary.json），按修改时间倒序。"""
    base = webdata.resolve(root, "sim/web/runs")
    runs = []
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            path = os.path.join(base, name, "summary.json")
            if not os.path.isfile(path):
                continue
            try:
                data = _read_json(path)
            except (OSError, ValueError):
                continue
            runs.append({"run": "sim/web/runs/%s" % name, "mtime": int(os.stat(path).st_mtime),
                         "scene": data.get("scene"), "n": data.get("n"),
                         "wins": (data.get("summary") or {}).get("wins")})
    runs.sort(key=lambda item: (-item["mtime"], item["run"]))
    return {"runs": runs}


LINEUP_SLOTS = 5


def _lineup_path(root):
    return webdata.resolve(root, "sim/web/lineups.json")


def _lineups_get(root):
    """读取已保存阵容；没有文件时返回 5 个空槽。"""
    path = _lineup_path(root)
    empty = {"left": [None] * LINEUP_SLOTS, "right": [None] * LINEUP_SLOTS}
    if not os.path.isfile(path):
        return empty
    try:
        data = _read_json(path)
    except (OSError, ValueError) as e:
        raise WebDataError("阵容文件读取失败：%s" % e)
    out = {}
    for key in ("left", "right"):
        value = data.get(key)
        out[key] = list(value) if isinstance(value, list) else list(empty[key])
    return out


def _lineups_post(root, body):
    """保存阵容：左右各 5 项，每项是阵容对象或 null。"""
    data = {}
    for key in ("left", "right"):
        value = body.get(key)
        if not isinstance(value, list) or len(value) != LINEUP_SLOTS:
            raise WebDataError("%s 应为 %d 项的列表（每项是阵容或 null）" % (key, LINEUP_SLOTS))
        data[key] = value
    _write_json(_lineup_path(root), data)
    return data


def _formation_decode(body):
    code = body.get("code")
    if not isinstance(code, str) or not code.strip():
        raise WebDataError("缺少阵型代码 code")
    return {"formation": decode(code)}


def _formation_encode(body):
    formation = body.get("formation")
    if not isinstance(formation, dict):
        raise WebDataError("缺少阵容 formation")
    return {"code": encode(formation), "note": ENCODED_NOTE}


def make_handler(root, web_dir, program_dir, sim=None):
    def param(query, name):
        values = query.get(name)
        if not values or not values[0]:
            raise WebDataError("缺少参数 %s" % name)
        return values[0]

    def existing_dir(rel, need_replay):
        path = webdata.resolve(root, rel)
        marker = os.path.join(path, "replay.json") if need_replay else path
        if not (os.path.isdir(path) and os.path.exists(marker)):
            raise NotFound("找不到：%s" % rel)
        return path

    def need_sim():
        if sim is None:
            raise SimUnavailable("服务未启用模拟功能")
        return sim

    def api(path, query):
        if path == "/api/runs":
            return webdata.list_runs(root)
        if path == "/api/summary":
            rel = param(query, "run")
            result = webdata.summarize_run(existing_dir(rel, False))
            result["run"] = rel
            return result
        if path == "/api/compare":
            a, b = param(query, "a"), param(query, "b")
            result = webdata.compare_runs(existing_dir(a, False), existing_dir(b, False))
            result["a"]["path"], result["b"]["path"] = a, b
            return result
        if path == "/api/replay":
            rel = param(query, "path")
            return webdata.load_replay(root, existing_dir(rel, True), program_dir)
        if path == "/api/catalog":
            return _catalog(need_sim())
        if path == "/api/presets":
            return _scene_list(need_sim())
        if path == "/api/plugins":
            return _plugin_list(need_sim(), param(query, "kind"))
        if path == "/api/hero-skills":
            return _hero_skills(need_sim())
        if path == "/api/element-skills":
            return _element_skills(need_sim())
        if path == "/api/summon":
            return _summon(need_sim(), param(query, "owner"))
        if path == "/api/unit-preview":
            return _unit_preview(need_sim(), param(query, "race_id"))
        if path == "/api/roster":
            return _roster(need_sim())
        if path == "/api/captures":
            return _captures(need_sim())
        if path == "/api/opponents":
            port = query.get("port")
            return _opponents(need_sim(), param(query, "pcap"), port[0] if port else None)
        if path == "/api/sim-battle":
            return _sim_battle(sim, root, param(query, "run"), param(query, "i"))
        if path == "/api/sim-runs":
            return _sim_runs(root)
        if path == "/api/sim-summary":
            return _sim_summary(root, param(query, "run"))
        if path == "/api/lineups":
            return _lineups_get(root)
        raise NotFound("未知接口：%s" % path)

    def post_api(path, body):
        if path == "/api/formation/decode":
            return _formation_decode(body)
        if path == "/api/formation/encode":
            return _formation_encode(body)
        if path == "/api/simulate":
            return _simulate(need_sim(), root, body)
        if path == "/api/lineups":
            return _lineups_post(root, body)
        raise NotFound("未知接口：%s" % path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):          # 不刷屏
            pass

        def _send(self, code, ctype, body):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, obj):
            self._send(code, TYPES[".json"], json.dumps(obj, ensure_ascii=False, default=str))

        def _fail(self, e):
            """异常 → HTTP 状态码：模拟资源不可用 503，布阵/路径/代码/养成编码问题 400，找不到 404。"""
            if isinstance(e, LineupError):
                self._json(400, {"error": str(e), "details": list(e.details)})
            elif isinstance(e, (WebDataError, FormationCodeError, PanelError)):
                self._json(400, {"error": str(e)})
            elif isinstance(e, (NotFound, FileNotFoundError)):
                self._json(404, {"error": str(e)})
            elif isinstance(e, SimUnavailable):
                self._json(503, {"error": str(e)})
            elif isinstance(e, ValueError):
                self._json(500, {"error": "JSON 解析失败：%s" % e})
            else:
                self._json(500, {"error": "服务器内部错误：%s" % e})

        def _read_body(self):
            """读取并解析 POST 请求体：只接受 1 MB 以内的 JSON 对象。"""
            length = self.headers.get("Content-Length")
            try:
                size = int(length)
            except (TypeError, ValueError):
                raise WebDataError("请求体过大或缺少长度")
            if size < 0 or size > POST_LIMIT:
                # 先读掉（有上限）再回 400：没读完就回复时 Windows 客户端偶尔收到「连接被中断」
                if 0 < size <= POST_LIMIT * 8:
                    self.rfile.read(size)
                self.close_connection = True
                raise WebDataError("请求体过大或缺少长度")
            ctype = self.headers.get("Content-Type") or ""
            if "application/json" not in ctype:
                raise WebDataError("请求体应为 application/json")
            try:
                data = json.loads(self.rfile.read(size).decode("utf-8") if size else "")
            except (UnicodeDecodeError, ValueError) as e:
                raise WebDataError("请求体不是合法的 JSON：%s" % e)
            if not isinstance(data, dict):
                raise WebDataError("请求体应为 JSON 对象")
            return data

        def do_GET(self):
            url = urlparse(self.path)
            if url.path.startswith("/api/"):
                try:
                    self._json(200, api(url.path, parse_qs(url.query)))
                except Exception as e:               # 统一在 _fail 里映射状态码，避免连接被直接断开
                    self._fail(e)
                return
            self._static(url.path)

        def do_POST(self):
            url = urlparse(self.path)
            if not url.path.startswith("/api/"):
                self._json(404, {"error": "未知接口：%s" % url.path})
                return
            try:
                body = self._read_body()
                self._json(200, post_api(url.path, body))
            except Exception as e:
                self._fail(e)

        def _static(self, path):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            try:
                full = webdata.resolve(web_dir, rel)
            except WebDataError:
                self._send(404, "text/plain; charset=utf-8", "找不到")
                return
            if not os.path.isfile(full):
                self._send(404, "text/plain; charset=utf-8", "找不到")
                return
            ext = os.path.splitext(full)[1].lower()
            ctype = TYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
            with open(full, "rb") as f:
                self._send(200, ctype, f.read())

    return Handler


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False                  # 端口被占用时必须绑定失败（web_main 据此报错退出）
    daemon_threads = True

    def server_bind(self):
        """绑定端口，但不做主机名反向解析。

        标准库 HTTPServer.server_bind 会调用 socket.getfqdn(host)；本机主机名是中文（「暗影精灵」），
        Windows 的反向解析返回 GBK 字节，Python 按 UTF-8 解码会抛 UnicodeDecodeError，服务直接起不来。
        server_name 只用于日志，这里直接用地址，避免依赖反向解析。
        """
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


def make_server(root, port, web_dir, program_dir, sim=None):
    return _Server(("127.0.0.1", port), make_handler(root, web_dir, program_dir, sim))
