import pytest

from aoqi_sim.jobs import base_job, is_speed, job_codes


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
    (22, "神攻"), (34, "神盾"), (11, "神速"), ("24-21", "神盾"),
    (None, None), (True, None), ("21-x", None), (38, None), (-9, None)])
def test_base_job_preserves_scene_behavior(job, expected):
    from aoqi_sim.handlers.scene_zhongyan import base_job as scene_base_job
    assert base_job(job) == expected
    assert scene_base_job(job) == expected
