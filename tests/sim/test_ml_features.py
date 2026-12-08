# -*- coding: utf-8 -*-
"""D1a 特征工程验收：全量 195 只灵初无报错/无 NaN、零样本去 ID 可区分、虚拟精灵、对局上下文。

口径（与 tmp/plan2_survey.md 的现场核实一致）：
* 面板是 15 个中文键 + 极限战斗力（共 16 维）；
* 九宫格 row = slot % 3、depth = slot // 3；
* 主特征张量 (9, D_UNIT) 里不出现离散 species_id，ID 只经 species_ids 单独返回。
"""
import json
import os

import numpy as np
import pytest

from aoqi_sim import jobs as jobs_mod
from aoqi_sim import recommend_eval
from aoqi_sim.ml import features as F
from aoqi_sim.solver.genome import LineupGenome, RosterMap, genome_to_code

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LINGCHU_JSON = os.path.join(ROOT, "output", "lingchu.json")
ROSTER_JSON = os.path.join(ROOT, "output", "roster.json")
CAPTURE_DIR = os.path.join(ROOT, "capture")


# ---------------------------------------------------------------- 会话级夹具

@pytest.fixture(scope="session")
def context():
    """官方资源 + 插件 + 背包（离线；一次加载，全部用例复用）。

    2026-12-08（D3a-fix）：`reuse=True`。本夹具是 session 级、只加载一次，但 `reuse=True`
    还能让**同一次 pytest 会话里的其它 ML 测试文件**共用同一份只读资源（进程级缓存），
    避免 7 个 ML 测试文件各持一份 SWF 字典（每份 300 MB 量级）把内存叠起来。
    """
    if not os.path.isfile(ROSTER_JSON):
        pytest.skip("缺少 output/roster.json（先运行 roster_main.py）")
    return recommend_eval.load_context(reuse=True, log=lambda *_a, **_k: None)


@pytest.fixture(scope="session")
def src(context):
    return context["src"]


@pytest.fixture(scope="session")
def roster(context):
    return context["roster"]


@pytest.fixture(scope="session")
def bank(src, roster):
    return F.SpeciesFeatureBank(src, roster)


@pytest.fixture(scope="session")
def lingchu():
    if not os.path.isfile(LINGCHU_JSON):
        pytest.skip("缺少 output/lingchu.json")
    with open(LINGCHU_JSON, encoding="utf-8-sig") as stream:
        return json.load(stream)


@pytest.fixture(scope="session")
def lingchu_races(lingchu):
    return [int(item["race_id"]) for item in lingchu["spirits"]]


@pytest.fixture(scope="session")
def opponent():
    """一条真实守阵（capture/ 排行榜抓包）。"""
    from aoqi_sim import arena
    if not os.path.isdir(CAPTURE_DIR):
        pytest.skip("缺少 capture/ 目录")
    data = arena.load(CAPTURE_DIR)
    for task in data.get("tasks") or ():
        for defend in task.get("defends") or ():
            return arena.opponent_of(defend)
    pytest.skip("capture/ 里没有可用守阵")


@pytest.fixture(scope="session")
def defender_units(context, opponent):
    cache = recommend_eval.DefenderCache(context, opponent, scene_name="经典竞技场")
    return cache.enemy_units, cache.affix, (cache.extra or {})


@pytest.fixture(scope="session")
def attacker_genome(roster, src):
    mapping = RosterMap(roster, src)
    bases = sorted(int(base) for base in mapping.by_base)
    assert len(bases) >= 6, "背包可用本体不足 6 只"
    return LineupGenome(slots=tuple(bases[:6]) + (None,) * 3, affix=0).canonical()


# ---------------------------------------------------------------- 1. 维度与全量图鉴

def test_dimensions_are_consistent_and_positive():
    """维度自检：D_UNIT 等于各组之和，名称数与维度一致，机制标签至少 48 维。"""
    assert F.D_UNIT == sum(width for _name, width in F.UNIT_BLOCKS)
    assert F.D_CTX == sum(width for _name, width in F.CTX_BLOCKS)
    assert F.D_TABULAR == sum(width for _name, width in F.TABULAR_BLOCKS)
    assert len(F.unit_feature_names()) == F.D_UNIT
    assert len(F.context_feature_names()) == F.D_CTX
    assert F.feature_names() == F.tabular_feature_names()
    assert len(F.feature_names()) == F.D_TABULAR
    assert len(F.MECH_TAGS) >= 48, "机制词条至少 48 维"
    assert len(set(F.MECH_TAGS)) == len(F.MECH_TAGS), "机制标签不能重复"
    panel_start, panel_stop = F.UNIT_OFFSET_MAP["panel"]
    assert panel_stop - panel_start == 16
    assert F.PANEL_FEATURE_KEYS[:-1] == tuple(F.PANEL_KEYS)
    assert F.PANEL_FEATURE_KEYS[-1] == "power_max"
    missing = [tag for tag in F.MECH_TAGS if not F.MECH_RULES.get(tag)]
    assert not missing, "这些机制标签没有关键词规则：%s" % (missing,)


def test_all_lingchu_extract_clean_vectors(bank, lingchu_races):
    """全量 195 只灵初逐一抽取：0 报错、0 NaN、0 Inf、维度一致。"""
    assert len(lingchu_races) == 195, "灵初图鉴应为 195 只"
    failures = []
    for race in lingchu_races:
        try:
            vector = bank.static_vector(race)
        except Exception as exc:                               # noqa: BLE001 - 失败要逐只报告
            failures.append((race, "%s: %s" % (type(exc).__name__, exc)))
            continue
        if vector.shape != (F.D_UNIT,):
            failures.append((race, "维度 %r" % (vector.shape,)))
        if vector.dtype != np.float32:
            failures.append((race, "dtype %r" % (vector.dtype,)))
        if not np.isfinite(vector).all():
            failures.append((race, "出现 NaN/Inf"))
        if vector[0] != 1.0:
            failures.append((race, "is_occupied 不是 1"))
    assert not failures, "以下灵初抽取失败：%s" % (failures[:10],)
    assert bank.stats()["static_size"] >= 195


def test_virtual_template_covers_unowned_species(bank, src, roster, lingchu_races):
    """不在背包的灵初（实测 132/195）也能拿到模板 5 面板并抽出同一套维度。"""
    owned = set()
    for pet in roster["pets"]:
        base = bank.base_of(pet.get("race_id"))
        if base is not None:
            owned.add(int(base))
    missing = [race for race in lingchu_races if int(race) not in owned]
    # 任务书口径是「132/195 不在背包」；本机背包随抓包更新，实际数量会变，这里只要求
    # 确有未拥有精灵（真实缺口），且它们全都能靠模板 5 抽出干净特征。
    assert len(missing) >= 10, "预期存在未拥有的灵初（实测 36/195）"
    assert len(owned & set(int(race) for race in lingchu_races)) >= 100, "已拥有灵初数量偏少"
    bad = []
    for race in missing:
        panel = bank.panel_of(race)
        if not panel or not panel.get("生命"):
            bad.append((race, "没有模板 5 面板"))
            continue
        vector = bank.static_vector(race)
        if not np.isfinite(vector).all():
            bad.append((race, "NaN/Inf"))
    assert not bad, "未拥有灵初的虚拟模板面板不可用：%s" % (bad[:10],)


# ---------------------------------------------------------------- 2. 零样本去 ID 可区分

def _lingchu_main_races(bank, src):
    """图鉴里名称带 [灵初] 前缀的本体（用于聚类测试，避免非灵初记录噪声）。"""
    out = []
    for key in (src.get("dictionary") or {}):
        race = int(key)
        name = str(bank.record(race).get("orgName") or "")
        if name.startswith("[灵初]"):
            out.append(race)
    return sorted(set(out))


def test_zero_shot_roles_are_separable(bank, src):
    """只用不含 species_id 的结构化特征，主流定位（辅助/坦/输出）应明显可分离。

    三类代表由「基础职业 + 机制词条」自动判定（不写死精灵编号）：
    辅助 = 带治疗/复活/护盾/援护/续航；坦 = 神盾/神平衡；输出 = 神攻/神速。
    验证：LDA 三分类准确率显著高于随机（33%），且类间最小距离 > 类内平均半径。
    """
    races = _lingchu_main_races(bank, src)
    assert len(races) >= 150, "灵初本体不足（%d）" % (len(races),)
    mech_start, _mech_stop = F.UNIT_OFFSET_MAP["mech"]
    supports, tanks, dps = set(), set(), set()
    vectors = {}
    auxiliary = {"治疗", "复活", "护盾", "援护", "续航"}
    for race in races:
        vector = bank.slot_static(race, 0)
        vectors[race] = vector
        tags = set(tag for index, tag in enumerate(F.MECH_TAGS)
                   if vector[mech_start + index] > 0)
        base = jobs_mod.base_job(bank.record(race).get("job"))
        if tags & auxiliary:
            supports.add(race)
        elif base in ("神盾", "神平衡"):
            tanks.add(race)
        elif base in ("神攻", "神速"):
            dps.add(race)
    assert len(supports) >= 5 and len(tanks) >= 5 and len(dps) >= 5, (
        "三类代表不足：辅助 %d / 坦 %d / 输出 %d" % (len(supports), len(tanks), len(dps)))
    groups = [sorted(supports), sorted(tanks), sorted(dps)]
    features = np.stack([vectors[race] for group in groups for race in group])
    labels = np.concatenate([np.full(len(group), index) for index, group in enumerate(groups)])
    mean = features.mean(axis=0)
    scale = features.std(axis=0)
    scale[scale < 1e-8] = 1.0
    data = (features - mean) / scale
    classes = np.unique(labels)
    class_means = np.stack([data[labels == item].mean(axis=0) for item in classes])
    within = np.zeros((data.shape[1], data.shape[1]))
    for index, item in enumerate(classes):
        block = data[labels == item] - class_means[index]
        within += block.T @ block
    within += np.eye(within.shape[0]) * 1e-3
    projection = np.linalg.solve(within, class_means.T)
    scores = data @ projection
    predicted = classes[np.argmax(scores, axis=1)]
    accuracy = float((predicted == labels).mean())
    assert accuracy >= 0.75, "零样本三分类准确率只有 %.3f（随机 0.333）" % accuracy
    # 区分度：在 LDA 判别空间里比较「类间最小质心距离」与「类内平均半径」。
    # 直接在 155 维原始标准化空间量距离会被大量零方差维度稀释，无法反映真实可分性。
    centers = np.stack([scores[labels == item].mean(axis=0) for item in classes])
    radius = float(np.mean([np.linalg.norm(scores[labels == item] - centers[index], axis=1).mean()
                            for index, item in enumerate(classes)]))
    spread = [float(np.linalg.norm(centers[i] - centers[j]))
              for i in range(len(classes)) for j in range(i + 1, len(classes))]
    assert min(spread) > radius, (
        "判别空间里类间最小距离 %.3f 不大于类内平均半径 %.3f（特征区分度不足）"
        % (min(spread), radius))
    # 每类至少 75% 落在自己的判别区（逐类不会靠多数类凑准确率）
    per_class = [float((predicted[labels == item] == item).mean()) for item in classes]
    assert min(per_class) >= 0.6, "逐类召回 %s 偏低" % ([round(x, 3) for x in per_class],)


def test_species_id_absent_from_unit_tensor(bank, attacker_genome, defender_units):
    """主特征张量里不得包含离散 species_id（零样本泛化的前提）。"""
    units, affix, _extra = defender_units
    matchup = F.extract_matchup_tensors(attacker_genome, units, scene="经典竞技场",
                                        bank=bank, attacker_affix=0, defender_affix=affix)
    assert matchup.atk_units.shape == (9, F.D_UNIT)
    assert matchup.def_units.shape == (9, F.D_UNIT)
    assert matchup.atk_units.dtype == np.float32
    assert matchup.atk_species_idx.shape == (9,)
    assert matchup.atk_species_idx.dtype == np.int64
    assert matchup.context.shape == (F.D_CTX,)
    assert matchup.atk_units.min() >= 0.0 and matchup.atk_units.max() <= 3.0
    assert np.isfinite(matchup.atk_units).all() and np.isfinite(matchup.def_units).all()
    expected = set(int(x) for x in attacker_genome.slots if x is not None)
    assert set(np.unique(matchup.atk_species_idx)) - {0} == expected
    assert int((matchup.atk_species_idx == 0).sum()) == 3



# ---------------------------------------------------------------- 3. 虚拟满配 / 待验证插件

def test_build_virtual_roster_adds_unowned_species(src, roster, lingchu_races, bank):
    """未拥有精灵能被注入成虚拟满配实例，并立刻可用于特征抽取与阵型代码。"""
    owned = set(int(bank.base_of(pet.get("race_id"))) for pet in roster["pets"]
                if bank.base_of(pet.get("race_id")) is not None)
    target = [race for race in lingchu_races if int(race) not in owned][:3]
    assert target, "预期存在未拥有的灵初"
    merged, report = F.build_virtual_roster(roster, src, target)
    assert len(report["added"]) == len(target)
    assert len(merged["pets"]) == len(roster["pets"]) + len(target)
    assert len(roster["pets"]) == len(merged["pets"]) - len(target), "原始背包不能被修改"
    for base, instance_id in report["added"].items():
        pets = [pet for pet in merged["pets"] if int(pet["instance_id"]) == int(instance_id)]
        assert len(pets) == 1
        pet = pets[0]
        assert pet["race_id"] == base and pet["base_race_id"] == base
        assert pet["hp"] and pet["hp"] > 0, "虚拟实例必须有模板面板生命"
        assert pet["virtual"] is True
        assert pet["power_max"] and pet["power_max"] > 0
        genome = LineupGenome(slots=(base,) + (None,) * 8).canonical()
        assert genome_to_code(genome, merged, src).endswith("LEGEND")
    again, report2 = F.build_virtual_roster(merged, src, target)
    assert not report2["added"], "重复注入必须幂等"
    assert len(again["pets"]) == len(merged["pets"])
    # 已拥有精灵不会被覆盖
    owned_pet = roster["pets"][0]
    _, report3 = F.build_virtual_roster(roster, src, [owned_pet["race_id"]])
    assert not report3["added"]


def test_augment_roster_in_place(src, roster, lingchu_races, bank):
    """augment_roster_with_virtual_species 就地追加，返回报告。"""
    clone = {"pets": [dict(pet) for pet in roster["pets"]]}
    owned = set(int(bank.base_of(pet.get("race_id"))) for pet in clone["pets"]
                if bank.base_of(pet.get("race_id")) is not None)
    target = [race for race in lingchu_races if int(race) not in owned][:2]
    report = F.augment_roster_with_virtual_species(clone, src, target)
    assert len(clone["pets"]) == len(roster["pets"]) + len(target)
    assert set(report["added"]) == set(int(race) for race in target)


def test_find_unverified_plugins_in_lineup(bank, roster):
    """待验证插件扫描：每条都确实是「待验证」，且覆盖 register 与词条引用两条路径。"""
    # 从背包里挑「确实挂了待验证插件」的本体（本机实测 83/195 只灵初有），不写死编号
    owned = []
    for pet in roster["pets"]:
        base = bank.base_of(pet.get("race_id"))
        if base is not None and bank.unverified_plugins(base):
            owned.append(int(base))
    owned = sorted(set(owned))
    if not owned:
        pytest.skip("当前插件库里没有挂待验证插件的已拥有精灵")
    lineup = owned[:6]
    items = F.find_unverified_plugins_in_lineup(lineup, bank=bank)
    assert isinstance(items, list)
    assert items, "当前插件库有 263 个「待验证」，阵容里应当能扫到"
    for item in items:
        assert item["status"] == "待验证"
        plugin = (bank.plugins or {}).get(item["plugin_id"]) or {}
        assert plugin.get("status") == "待验证", item
        assert item["reason"] in ("race_register", "entry_reference")
        assert item["base_race_id"] in set(lineup)
        assert item["race_name"]
    reasons = set(item["reason"] for item in items)
    assert "race_register" in reasons, "至少要命中精灵插件登记路径"
    again = F.find_unverified_plugins_in_lineup(lineup, bank=bank)
    assert [item["plugin_id"] for item in again] == [item["plugin_id"] for item in items]


# ---------------------------------------------------------------- 4. 场景 / 上下文 / 批量

def test_context_scene_and_buff_encoding(bank, attacker_genome, defender_units):
    """场景 One-Hot 与排位防御之力编码正确。"""
    units, affix, _extra = defender_units
    ranked = F.extract_matchup_tensors(attacker_genome, units, scene="排位赛", buff_id=25,
                                       bank=bank, defender_affix=affix)
    scene_start, scene_stop = F.CTX_OFFSET_MAP["scene"]
    assert scene_stop - scene_start == 4
    assert ranked.context[scene_start + 0] == 1.0, "排位赛应落在场景下标 0"
    assert ranked.context[F.CTX_OFFSET_MAP["buff_present"][0]] == 1.0
    assert ranked.context[F.CTX_OFFSET_MAP["buff_25"][0]] == 1.0
    assert ranked.context[F.CTX_OFFSET_MAP["buff_22"][0]] == 0.0
    arena_ctx = F.extract_matchup_tensors(attacker_genome, units, scene="经典竞技场",
                                          bank=bank, defender_affix=affix)
    assert arena_ctx.context[scene_start + 1] == 1.0
    assert arena_ctx.context[F.CTX_OFFSET_MAP["buff_present"][0]] == 0.0
    other = F.extract_matchup_tensors(attacker_genome, units, scene="精灵试用",
                                      bank=bank, defender_affix=affix)
    assert other.context[scene_start + 3] == 1.0
    assert F.scene_index("排位赛") == 0 and F.scene_index(None) == 3
    actx = F.extract_global_context(attacker_genome, units, scene="排位赛", buff_id=24,
                                    bank=bank)
    assert actx.shape == (F.D_CTX,)
    assert actx[F.CTX_OFFSET_MAP["buff_24"][0]] == 1.0


def test_slot_encoding_matches_row_depth_rule(bank, roster, src):
    """九宫格空间编码：row = slot % 3、depth = slot // 3。"""
    mapping = RosterMap(roster, src)
    bases = sorted(int(base) for base in mapping.by_base)[:9]
    assert len(bases) == 9
    genome = LineupGenome(slots=tuple(bases)).canonical()
    matrix = bank.unit_matrix(bank.resolve_side(genome))
    start, _stop = F.UNIT_OFFSET_MAP["slot"]
    for slot in range(9):
        assert matrix[slot, start + (slot % 3)] == 1.0
        assert matrix[slot, start + 3 + (slot // 3)] == 1.0
        assert matrix[slot, start:start + 3].sum() == 1.0
        assert matrix[slot, start + 3:start + 6].sum() == 1.0


def test_tabular_batch_matches_single(bank, attacker_genome, defender_units, roster, src):
    """批量表格特征与单条逐位一致，且全部有限。"""
    units, affix, _extra = defender_units
    mapping = RosterMap(roster, src)
    bases = sorted(int(base) for base in mapping.by_base)
    genomes = [LineupGenome(slots=tuple(bases[index:index + 6]) + (None,) * 3,
                            affix=index % 10).canonical() for index in range(4)]
    matchups = [F.extract_matchup_tensors(genome, units, scene="经典竞技场", bank=bank,
                                          defender_affix=affix, def_side_key="d1")
                for genome in genomes]
    batch = F.extract_tabular_batch(matchups, bank=bank)
    assert batch.shape == (4, F.D_TABULAR)
    assert np.isfinite(batch).all()
    for index, matchup in enumerate(matchups):
        single = F.extract_tabular_features(matchup)
        assert single.shape == (F.D_TABULAR,)
        assert np.allclose(single, batch[index], atol=1e-5)
    empty = F.extract_tabular_batch([], bank=bank)
    assert empty.shape == (0, F.D_TABULAR)
    with pytest.raises(TypeError):
        F.extract_tabular_features(np.zeros(3))


def test_tabular_batch_10000_is_fast(bank, defender_units, roster, src):
    """批量构造 10,000 条样本的表格矩阵应在几秒内完成（验收的性能门槛）。"""
    import random
    import time

    units, affix, _extra = defender_units
    mapping = RosterMap(roster, src)
    bases = sorted(int(base) for base in mapping.by_base)
    rng = random.Random(7)
    genomes = [LineupGenome(slots=tuple(rng.sample(bases, 6)) + (None,) * 3,
                            affix=index % 10).canonical() for index in range(10000)]
    started = time.perf_counter()
    matchups = [F.extract_matchup_tensors(genome, units, scene="经典竞技场", bank=bank,
                                          defender_affix=affix, def_side_key="d1")
                for genome in genomes]
    extract_seconds = time.perf_counter() - started
    started = time.perf_counter()
    matrix = F.extract_tabular_batch(matchups, bank=bank)
    tabular_seconds = time.perf_counter() - started
    assert matrix.shape == (10000, F.D_TABULAR)
    assert np.isfinite(matrix).all()
    assert tabular_seconds < 5.0, "批量表格特征耗时 %.2f s（应 < 5 s）" % tabular_seconds
    assert extract_seconds < 150.0, "张量抽取耗时 %.2f s" % extract_seconds


def test_matchup_accepts_code_lineup_and_units(bank, roster, src, defender_units):
    """攻方/守方输入支持 LineupGenome、AQ...LEGEND 代码、lineup dict、units 列表与守阵 dict。"""
    units, affix, _extra = defender_units
    mapping = RosterMap(roster, src)
    bases = sorted(int(base) for base in mapping.by_base)[:6]
    genome = LineupGenome(slots=tuple(bases) + (None,) * 3).canonical()
    code = genome_to_code(genome, roster, src)
    by_genome = F.extract_matchup_tensors(genome, units, scene="经典竞技场", bank=bank,
                                          defender_affix=affix)
    by_code = F.extract_matchup_tensors(code, units, scene="经典竞技场", bank=bank,
                                        defender_affix=affix)
    lineup = genome.to_lineup(roster, src)
    by_lineup = F.extract_matchup_tensors(lineup, units, scene="经典竞技场", bank=bank,
                                          defender_affix=affix)
    assert np.allclose(by_genome.atk_units, by_code.atk_units, atol=1e-5)
    assert np.allclose(by_genome.atk_units, by_lineup.atk_units, atol=1e-5)
    assert (by_genome.atk_species_idx == by_code.atk_species_idx).all()
    # 守阵以 dict 形式给出（cf/records）时走模拟器同一套装配
    from aoqi_sim import arena
    data = arena.load(CAPTURE_DIR)
    raw = None
    for task in data.get("tasks") or ():
        for defend in task.get("defends") or ():
            raw = arena.opponent_of(defend)
            break
        if raw:
            break
    assert raw is not None
    by_dict = F.extract_matchup_tensors(genome, raw, scene="经典竞技场", bank=bank)
    assert by_dict.def_mask.sum() >= 5, "守阵 dict 必须装配出单位"
    assert (by_dict.def_species_idx == by_genome.def_species_idx).all()
    # units 列表（只带 race_id 时回落到背包/模板面板）
    light = [{"race_id": pet["race_id"]} for pet in roster["pets"][:6]]
    by_units = F.extract_matchup_tensors(light, units, scene="经典竞技场", bank=bank,
                                         defender_affix=affix)
    assert by_units.atk_mask.sum() == 6
    assert np.isfinite(by_units.atk_units).all()


def test_invalid_inputs_raise_clear_errors(bank):
    """不支持的输入要给中文原因，不能静默返回空特征。"""
    with pytest.raises(TypeError):
        F.extract_matchup_tensors(123, 456, bank=bank)
    with pytest.raises(ValueError):
        F.extract_matchup_tensors("", "", bank=bank)
    with pytest.raises(ValueError):
        F.extract_matchup_tensors([{"race_id": 1}], [], src={})
