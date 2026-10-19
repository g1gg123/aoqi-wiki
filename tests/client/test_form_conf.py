# -*- coding: utf-8 -*-
"""官方形态表 `MultipleFormPetConfig.FORM_CONF` 的解析（`aoqi_client/forms.py`）。

真资源解析用离线缓存里的 `multipleformpetservice`（没有缓存就 skip，不联网）；
坏数据必须抛异常，由 `sources._optional_table` 记成「解析失败」而不是静默当空表。
"""
import glob
import os

import pytest

from aoqi_client import resources
from aoqi_client.forms import load_form_conf
from aoqi_client.swf import SwfError

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE = os.path.join(ROOT, "cache", "play", "multipleformpet", "multipleformpetservice~*.swf")


def _cached():
    paths = sorted(glob.glob(CACHE))
    return paths[-1] if paths else None


@pytest.mark.skipif(_cached() is None, reason="离线缓存里没有 multipleformpetservice（先联网下载一次）")
def test_load_form_conf_from_real_service():
    with open(_cached(), "rb") as stream:
        groups = load_form_conf(stream.read())
    assert len(groups) >= 193, "官方形态表组数异常：%d" % len(groups)
    assert all(2 <= len(group) <= 4 for group in groups), "官方形态表组大小应全在 2–4"
    # 用户点名的四只（含双生龙尊 = 天刑圣裁/天刑罪裁）
    for group in ([6576, 6581, 6586, 6591], [7237, 7238], [7545, 7546], [6531, 6532]):
        assert group in groups, "官方形态表里找不到 %s" % (group,)
    # 去重后的 raceId 数与官方表规模一致（415 个 → 至少 400）
    assert len({race for group in groups for race in group}) >= 400


def test_load_form_conf_rejects_broken_swf():
    with pytest.raises((SwfError, ValueError)):
        load_form_conf(b"")


def test_resources_register_multipleformpet():
    assert resources.NEEDED["multipleformpet"] == "multipleformpet/multipleformpetservice"
