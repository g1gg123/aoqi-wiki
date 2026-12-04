import pytest

from aoqi_sim.jobs import base_job, base_job_of_code, is_known_code, is_speed, job_codes


@pytest.mark.parametrize("job, expected", [(None, []), (True, []), (False, []),
    (1.5, []), ([], []), ({}, []), (21, [21]), (0, [0]), (-1, [-1]),
    ("38-31", [38, 31]), (" 19, 29-23 ", [19, 29, 23]),
    ("", []), ("21-x", []), ("21,", []), ("-21", [])])
def test_job_codes(job, expected):
    assert job_codes(job) == expected


@pytest.mark.parametrize("job, expected", [("38-31", True), ("19,29-23", False),
    (21, True), (None, False), ("31,21", True), (11, False), (True, False)])
def test_is_speed(job, expected):
    assert is_speed(job) is expected


@pytest.mark.parametrize("job, expected", [("38-31", "神速"), ("19,29-23", "神平衡"),
    (22, "神攻"), (34, "神盾"), (11, None), ("24-21", "神盾"),
    (None, None), (True, None), ("21-x", None), (38, None), (-9, None)])
def test_base_job_maps_job_codes(job, expected):
    assert base_job(job) == expected


@pytest.mark.parametrize("job, expected", [
    # 复合幻元/天觉码：真基础职业在**末段**，首段的 42/43 是特殊职业，不能截胡
    ("42,28-23", "神平衡"),      # 昆吾四版（7552/7560/7564/7566），真值 23
    ("43-31", "神速"),           # [炫彩]桃汽魔法·亚咪 7446，真值 31
    ("42-24", "神盾"),           # 剑圣奥奇 6053
    ("43-22", "神攻"),           # 唤魔奥奇 6055
    ("42-21", "神速"),           # 追猎奥奇 6057
])
def test_base_job_skips_special_codes_before_real_base(job, expected):
    """Wave 16 P0-1：42/43 是幻元师（特殊职业），不能按个位判成神攻/神平衡。"""
    assert base_job(job) == expected


@pytest.mark.parametrize("job", [1, 2, 3, 4, 11, 12, 13, 14, 40, 41, 42, 43])
def test_base_job_rejects_non_base_codes(job):
    """反向锁：个位 1–4 的非基础职业码（利爪/魔法/射击/治疗/巨人/世界BOSS/天觉者/幻元师）一律 None。"""
    assert base_job(job) is None


@pytest.mark.parametrize("code, expected", [
    (1, None), (11, None), (41, None), (42, None), (43, None),
    (21, "神速"), (31, "神速"), (22, "神攻"), (32, "神攻"),
    (23, "神平衡"), (33, "神平衡"), (24, "神盾"), (34, "神盾"),
])
def test_base_job_of_code_uses_whitelist(code, expected):
    """base_job_of_code 与 base_job 同一套白名单（旧实现用 %10，42 会返回神攻）。"""
    assert base_job_of_code(code) == expected


@pytest.mark.parametrize("code", [1, 11, 13, 14, 44, 91])
def test_is_known_code_without_table_rejects_unknown(code):
    """没有官方表时只认 FALLBACK_JOB_NAMES：个位 1–4 的兜底已去掉（P2-1）。"""
    assert is_known_code(code) is False


@pytest.mark.parametrize("code", [21, 31, 22, 42, 43, 28, 40])
def test_is_known_code_without_table_keeps_fallback_codes(code):
    assert is_known_code(code) is True
