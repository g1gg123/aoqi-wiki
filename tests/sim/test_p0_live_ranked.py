# -*- coding: utf-8 -*-
"""Phase 0：实时排位读阵（`16_6_2` 顶层 `bi`）→ `pvp_input` → 引擎，及配套的空阵营/空位告警。

覆盖：
1. 真实 `capture/` 里带 `bi ∈ {22, 24, 26}` 的排位守阵消息：`opponent_from_message` 保留
   `defense_buff`，`pvp_input` 写入 `sources.defense_buff` 并挂上对应场景处理器，开战效果真实生效，
   引擎能正常跑出胜负；
2. 无 `bi` 的竞技场消息兼容（不出现 `defense_buff`、不挂排位处理器）；
3. 空阵营 / 全部精灵不在背包的阵型代码在装配期抛清晰中文 `LineupError`（team 0 / team 1）；
4. `cf.ps` 的 `-1` 空位不产生无害告警；真实缺记录/非法格位的告警不被吞掉；
5. `live.py` 的快照：`bi` 进入 `buff_id`，`-1` 空位归一成 0，原始消息保持原样。
"""
import copy
import functools
import glob
import json
import os

import pytest

from aoqi_client.gamemsg import decode_messages
from aoqi_client.pcap import server_streams
from aoqi_sim import live
from aoqi_sim.engine import Engine
from aoqi_sim.handlers import load_handlers
from aoqi_sim.lineup import LineupError, lineup_from_opponent, pvp_input, trial_input
from aoqi_sim.opponents import opponent_from_message
from aoqi_sim.plugins import load_dir
from aoqi_sim.presets import load_presets
from aoqi_sim.sources import load_sources

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_PLAY = os.path.join(ROOT, "cache", "play")
ROSTER_PATH = os.path.join(ROOT, "output", "roster.json")
CAPTURE_DIR = os.path.join(ROOT, "capture")
GAME_PORTS = (8000, 8001)
# 本赛季（2026-11-27 换季）排位守阵的防御之力：22/24/26；25 多职协同已退场（处理器保留供历史回放）。
BUFF_HANDLERS = {22: "scene:战意强化", 24: "scene:强敌限制", 26: "scene:繁花成阵"}
BUFF_CALLBACKS = {22: "_willpower_start", 24: "_strong_enemy_init", 26: "_flower_start"}
EMPTY_PS = "0#0#0#0#0#0#0#0#0"
MINUS_ONE_PS = "-1#-1#-1#-1#-1#-1#-1#-1#-1"


# ---------------------------------------------------------------- 真实抓包

@functools.lru_cache(maxsize=1)
def _capture_messages():
    """扫描 `capture/*.pcapng`，返回 {"paiwei": {bi: 消息}, "arena": 第一条 16_24_F}。"""
    paiwei, arena = {}, None
    for path in sorted(glob.glob(os.path.join(CAPTURE_DIR, "*.pcapng"))):
        with open(path, "rb") as stream:
            data = stream.read()
        for server in server_streams(data, GAME_PORTS):
            decoded, _warnings = decode_messages(server)
            for _start, _end, message in decoded:
                if not isinstance(message, dict):
                    continue
                cmd = message.get("_cmd")
                if cmd == "16_6_2":
                    buff = message.get("bi")
                    if buff in BUFF_HANDLERS and buff not in paiwei:
                        paiwei[buff] = message
                elif cmd == "16_24_F" and arena is None:
                    arena = message
        if len(paiwei) == len(BUFF_HANDLERS) and arena is not None:
            break
    return {"paiwei": paiwei, "arena": arena}


@pytest.fixture(scope="module")
def messages():
    data = _capture_messages()
    if not data["paiwei"]:
        pytest.skip("capture/ 里没有 16_6_2 排位守阵消息（需要真实抓包）")
    return data


# ---------------------------------------------------------------- 真实资源

def _resource_files():
    """只用本地离线缓存 `cache/play`，不联网；缺文件返回 None（测试跳过）。"""
    if not os.path.isdir(CACHE_PLAY):
        return None
    from aoqi_client.resources import NEEDED

    files = {}
    for key, path in NEEDED.items():
        found = glob.glob(os.path.join(CACHE_PLAY, *path.split("/")) + "~*.swf")
        if not found:
            return None
        with open(max(found, key=os.path.getmtime), "rb") as stream:
            files[key] = stream.read()
    return files


def _sample_message(messages):
    """任选一条真实的排位守阵（优先 26），避免某份抓包缺某个 bi 时 KeyError。"""
    for buff in (26, 24, 22, 25):
        if buff in messages["paiwei"]:
            return messages["paiwei"][buff]
    return next(iter(messages["paiwei"].values()))


def _left_race(src, roster):
    """背包里、图鉴能查到的灵初本体：优先 7257（日常验证用），否则第一只符合条件的。"""
    from aoqi_client.lingchu import is_lingchu_main

    have = {pet["race_id"] for pet in roster.get("pets") or []}
    have |= {pet.get("base_race_id") for pet in roster.get("pets") or [] if pet.get("base_race_id")}
    if 7257 in have and str(7257) in (src.get("dictionary") or {}):
        return 7257
    for pet in roster.get("pets") or []:
        race = pet.get("race_id")
        item = (src.get("dictionary") or {}).get(str(race))
        if item and is_lingchu_main(item):
            return race
    return None


def _missing_race(src, roster):
    """图鉴里有、背包（含皮肤本体）里完全没有的 raceId：用来验证「全部精灵不在背包」。"""
    have = {pet["race_id"] for pet in roster.get("pets") or []}
    have |= {pet.get("base_race_id") for pet in roster.get("pets") or [] if pet.get("base_race_id")}
    for race, pet in (src.get("dictionary") or {}).items():
        try:
            race_id = int(race)
        except (TypeError, ValueError):
            continue
        if race_id in have or not isinstance(pet, dict):
            continue
        if pet.get("canSeeinBook") in (1, "1") and pet.get("orgName"):
            return race_id
    return None


@pytest.fixture(scope="module")
def world():
    files = _resource_files()
    if files is None:
        pytest.skip("离线缓存 cache/play 不完整（无法加载官方资源）")
    if not os.path.isfile(ROSTER_PATH):
        pytest.skip("没有 output/roster.json（无法构建 PVP 我方阵容）")
    src = load_sources(files)
    with open(ROSTER_PATH, encoding="utf-8") as stream:
        roster = json.load(stream)
    if not roster.get("pets"):
        pytest.skip("output/roster.json 里没有精灵")
    left_race = _left_race(src, roster)
    missing_race = _missing_race(src, roster)
    if left_race is None or missing_race is None:
        pytest.skip("背包/图鉴里找不到可用于测试的本体")
    from aoqi_client.formation_code import encode

    code = encode({"v": 0, "sc": {}, "ps": [{"p": 0, "r": left_race}]})
    plugins = load_dir(os.path.join(ROOT, "plugins"))
    presets = load_presets(os.path.join(ROOT, "presets"))
    handlers = set(load_handlers())
    return {"src": src, "roster": roster, "code": code, "left_race": left_race,
            "missing_race": missing_race, "plugins": plugins, "presets": presets,
            "handlers": handlers}


def _assemble(world, opponent, scene="排位赛"):
    inp, warnings, _formation = pvp_input(world["src"], world["code"], world["roster"], opponent,
                                          scene, world["presets"], world["plugins"], None, world["handlers"])
    return inp, warnings


# ---------------------------------------------------------------- 1. opponent_from_message 保留 bi

def test_opponent_from_message_keeps_top_level_bi():
    payload = {"_cmd": "16_6_2", "r": 1, "bi": 25,
               "p": {"uid": 24088786, "n": "重楼锁雾", "cf": {"ps": MINUS_ONE_PS}, "cl": []}}
    opponent = opponent_from_message(payload)
    assert opponent["defense_buff"] == 25
    assert opponent["uid"] == 24088786


def test_opponent_from_message_normalizes_buff_spellings():
    base = {"uid": 1, "name": "甲", "cf": {"ps": EMPTY_PS}, "cl": []}
    assert opponent_from_message(dict(base, bi="22"))["defense_buff"] == 22
    assert opponent_from_message(dict(base, bi=24.0))["defense_buff"] == 24
    # 简单形状（实时快照/前端直接塞）：defense_buff / buff_id 也认
    assert opponent_from_message(dict(base, defense_buff=25))["defense_buff"] == 25
    assert opponent_from_message(dict(base, buff_id=24))["defense_buff"] == 24
    # 消息顶层优先于玩家对象
    nested = {"_cmd": "16_6_2", "bi": 25, "p": dict(base, defense_buff=22)}
    assert opponent_from_message(nested)["defense_buff"] == 25
    # 0 / null / 非整数都是 None（没有防御之力），不抛异常
    assert opponent_from_message(dict(base, bi=0))["defense_buff"] is None
    assert opponent_from_message(dict(base, bi=None))["defense_buff"] is None
    assert opponent_from_message(dict(base, bi="不是数字"))["defense_buff"] is None
    # 普通竞技场消息保持旧形状（不新增键）
    plain = opponent_from_message({"_cmd": "16_24_F", "p": dict(base)})
    assert "defense_buff" not in plain


def _scene_api(engine, team):
    """取某方最后一条场景处理器绑定（HandlerAPI 本体；场景处理器在建引擎时最后追加）。"""
    return next(item for item in reversed(engine.handler_bindings) if item.team == team)


# ---------------------------------------------------------------- 2. 真实排位守阵：装配 + 引擎

@pytest.mark.parametrize("buff_id", [22, 24, 26])
def test_real_ranked_buff_reaches_sources_and_engine(world, messages, buff_id):
    message = copy.deepcopy(messages["paiwei"].get(buff_id))
    if message is None:
        pytest.skip("capture/ 里没有 bi=%s 的 16_6_2 消息" % buff_id)
    message["bi"] = buff_id                          # 兼容字符串/浮点写法
    opponent = opponent_from_message(message)
    assert opponent["defense_buff"] == buff_id

    inp, warnings = _assemble(world, opponent)
    record = inp["sources"]["defense_buff"]["1"]
    assert record["team"] == 1 and record["id"] == buff_id
    assert record["handler"] == BUFF_HANDLERS[buff_id]
    assert BUFF_HANDLERS[buff_id] in inp["scene"]["handlers"]["1"]
    assert all(" -1 " not in text for text in warnings)

    inp["scene"]["seed"] = 0
    engine = Engine(inp, world["plugins"])
    callbacks = [fn.__name__ for apis in engine.handler_bindings
                 for fns in (getattr(apis, "callbacks", {}) or {}).values() for fn, _dead in fns]
    assert BUFF_CALLBACKS[buff_id] in callbacks, callbacks

    # 开战效果（不只是元数据）：
    engine.begin()
    if buff_id == 22:                                # 战意强化：守方全员开战 200 万灵盾
        shields = [unit.shield for unit in engine.units.values() if unit.team == 1]
        assert shields and max(shields) >= 2000000
    elif buff_id == 24:                              # 强敌限制：大回合开始敌阵全员双攻 -15 万
        engine.begin_round(1)
        down = [unit.flat.get("超物攻", 0.0) for unit in engine.units.values() if unit.team == 0]
        assert any(value <= -150000 for value in down), down
    else:                                            # 繁花成阵：开战只做条件判定，真实阵容不一定满足
        assert isinstance(_scene_api(engine, 1)._paiwei_flower_active, bool)
        engine.begin_round(1)                        # 前 3 个大回合的授予逻辑不报错、能正常推进

    # 能正常跑出胜负（另起一份，避免重复 begin）
    fresh = copy.deepcopy(inp)
    result = Engine(fresh, world["plugins"]).run()
    assert result["winner"] in (0, 1)
    assert result["reason"]


def test_arena_message_without_bi_stays_compatible(world, messages):
    message = copy.deepcopy(messages["arena"])
    if message is None:
        pytest.skip("capture/ 里没有 16_24_F 竞技场对手阵容")
    opponent = opponent_from_message(message)
    assert "defense_buff" not in opponent
    inp, _warnings = _assemble(world, opponent, scene="经典竞技场")
    assert "defense_buff" not in inp["sources"]
    result = Engine(copy.deepcopy(inp), world["plugins"]).run()
    assert result["winner"] in (0, 1)


def test_webserver_pvp_body_with_live_message_carries_buff(world, messages):
    """与前端「开始战斗」一致的 API 契约：right.pvp.message（含 defense_buff）→ pvp_input → sources。"""
    from aoqi_sim import webserver

    sample = copy.deepcopy(_sample_message(messages))
    player = sample["p"]
    buff = sample.get("bi")
    message = {"uid": player["uid"], "name": player.get("n") or "",
               "cf": player.get("cf") or {},
               "cl": [record for record in (player.get("cl") or []) if isinstance(record, dict)],
               "defense_buff": buff}
    body = {"scene": "排位赛",
            "left": {"formation": {"ps": [], "sc": {}}, "extras": {}, "affix": 0,
                     "scene_plugins_off": [], "scene_plugins_add": [],
                     "pvp": {"code": world["code"]}},
            "right": {"formation": {"ps": [], "sc": {}}, "extras": {}, "affix": 0,
                      "scene_plugins_off": [], "scene_plugins_add": [],
                      "pvp": {"message": message}}}

    class Sim(object):
        roster_dir = ROOT

        def src(self):
            return world["src"]

        def presets(self):
            return world["presets"]

        def plugins(self):
            return world["plugins"]

        def handler_races(self):
            return world["handlers"]

    inp, _warnings, _formation = webserver._pvp_simulate(Sim(), body, "排位赛", world["plugins"])
    record = inp["sources"]["defense_buff"]["1"]
    assert record["id"] == buff
    assert record["handler"] == BUFF_HANDLERS[buff]
    assert BUFF_HANDLERS[buff] in inp["scene"]["handlers"]["1"]


# ---------------------------------------------------------------- 3. 空阵营前置硬校验

def test_pvp_input_rejects_empty_team0(world, messages):
    from aoqi_client.formation_code import encode

    opponent = opponent_from_message(copy.deepcopy(_sample_message(messages)))
    code = encode({"v": 0, "sc": {}, "ps": []})
    with pytest.raises(LineupError) as exc:
        pvp_input(world["src"], code, world["roster"], opponent, "排位赛",
                  world["presets"], world["plugins"], None, world["handlers"])
    text = str(exc.value)
    assert "阵营 0" in text and "左阵" in text
    assert "阵型代码里没有可用的上阵精灵" in text


def test_pvp_input_rejects_team0_all_not_in_bag(world, messages):
    from aoqi_client.formation_code import encode

    opponent = opponent_from_message(copy.deepcopy(_sample_message(messages)))
    code = encode({"v": 0, "sc": {}, "ps": [{"p": 0, "r": world["missing_race"]}]})
    with pytest.raises(LineupError) as exc:
        pvp_input(world["src"], code, world["roster"], opponent, "排位赛",
                  world["presets"], world["plugins"], None, world["handlers"])
    text = str(exc.value)
    assert "阵营 0" in text and "左阵" in text
    assert "背包" in text and "跳过" in text


def test_pvp_input_rejects_empty_team1(world):
    opponent = {"uid": 1, "name": "空阵", "cf": {"ps": MINUS_ONE_PS}, "records": {},
                "defense_buff": 25}
    with pytest.raises(LineupError) as exc:
        _assemble(world, opponent)
    text = str(exc.value)
    assert "阵营 1" in text and "右阵" in text
    assert "0 / -1" in text


def test_trial_input_rejects_empty_sides(world):
    side = {"formation": {"ps": [], "sc": {}}, "extras": {}, "affix": 0,
            "scene_plugins_off": [], "scene_plugins_add": []}
    with pytest.raises(LineupError) as exc:
        trial_input(world["src"], side, side, "精灵试用", {}, world["plugins"])
    text = str(exc.value)
    assert "阵营 0" in text and "阵营 1" in text


# ---------------------------------------------------------------- 4. cf.ps 的 -1 空位

def _with_ps(message, ps):
    payload = copy.deepcopy(message)
    payload["p"]["cf"]["ps"] = ps
    return payload


def _first_zero_slot(ps):
    """第一个空位 0 的下标；没有返回 None（只改整格，不在多位数中间乱替换）。"""
    parts = str(ps).split("#")
    for index, part in enumerate(parts):
        if part.strip() == "0":
            return index, parts
    return None, parts


def test_minus_one_empty_slots_do_not_warn(world, messages):
    message = copy.deepcopy(_sample_message(messages))
    index, parts = _first_zero_slot(message["p"]["cf"]["ps"])
    if index is None:
        pytest.skip("这条真实守阵没有 0 空位，无法构造 -1 对照")
    minus_parts = list(parts)
    minus_parts[index] = "-1"
    minus = "#".join(minus_parts)
    zero = "#".join(parts)
    opponent_minus = opponent_from_message(_with_ps(message, minus))
    opponent_zero = opponent_from_message(_with_ps(message, zero))
    formation_minus, units_minus, _p, _e, warnings_minus = lineup_from_opponent(world["src"], opponent_minus)
    formation_zero, units_zero, _p, _e, _warnings_zero = lineup_from_opponent(world["src"], opponent_zero)
    assert [unit["slot"] for unit in units_minus] == [unit["slot"] for unit in units_zero]
    assert formation_minus["ps"] == formation_zero["ps"]
    assert all("-1" not in text for text in warnings_minus), warnings_minus


def test_real_abnormal_slots_still_warn(world, messages):
    message = copy.deepcopy(_sample_message(messages))
    parts = str(message["p"]["cf"]["ps"]).split("#")
    parts[1] = "999999"                              # 正数但记录缺失：真实异常，必须告警
    parts[2] = "-2"                                  # 非 -1 的负数：非法格位，必须告警
    opponent = opponent_from_message(_with_ps(message, "#".join(parts)))
    _formation, _units, _p, _e, warnings = lineup_from_opponent(world["src"], opponent)
    assert any("999999" in text and "不在消息里" in text for text in warnings), warnings
    assert any("-2" in text and "不是合法的实例编号" in text for text in warnings), warnings


# ---------------------------------------------------------------- 5. live.py：bi 与 -1

def test_live_item_from_message_reads_bi(messages):
    message = copy.deepcopy(_sample_message(messages))
    item = live.item_from_message(message["p"], message=message, cmd="16_6_2")
    assert item["buff_id"] == message.get("bi")
    assert item["cmd"] == "16_6_2"


def test_live_snapshot_normalizes_minus_one_and_keeps_raw_message(messages):
    message = copy.deepcopy(_sample_message(messages))
    index, parts = _first_zero_slot(message["p"]["cf"]["ps"])
    if index is None:
        pytest.skip("这条真实守阵没有 0 空位，无法构造 -1 对照")
    minus_parts = list(parts)
    minus_parts[index] = "-1"
    minus = "#".join(minus_parts)
    payload = _with_ps(message, minus)
    snapshot = live.build_snapshot(payload["p"], message=payload, cmd="16_6_2")
    assert snapshot["mode"] == "paiwei"
    assert snapshot["item"]["buff_id"] == message.get("bi")
    assert snapshot["item"]["formation"]["ps"].split("#")[index] == "0"
    assert all("-1" not in text for text in snapshot["warnings"]), snapshot["warnings"]
    # 原始消息（下载 JSON / 调试用）保持真实写法
    assert payload["p"]["cf"]["ps"] == minus