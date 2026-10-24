# -*- coding: utf-8 -*-
"""真实 `126_1` 帧的整帧逐字节重建（只读主仓库 `capture/`，文件不在就跳过）。

对应任务 C 节：`roster-20261015-113156.pcapng` 里的 2 条 `126_1` 必须能被
「阵容描述（从参数明文反解）+ 会话状态 + 同会话样板帧的成员顺序」重建出**整帧**。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAIN_ROOT = os.path.dirname(os.path.dirname(ROOT))
CAPTURE = os.path.join(MAIN_ROOT, "capture", "roster-20261015-113156.pcapng")
sys.path.insert(0, os.path.join(ROOT, "tools", "uplink"))

import member_order as M        # noqa: E402
import verify_real              # noqa: E402

pytestmark = pytest.mark.skipif(not os.path.exists(CAPTURE),
                                reason="主仓库 capture/ 里没有真实 126_1 抓包")


@pytest.fixture(scope="module")
def capture():
    return verify_real.read_capture(CAPTURE)


def test_capture_has_two_trial_frames(capture):
    items = verify_real._trial_frames(capture)
    assert len(items) == 2
    # 两条帧的参数明文长度（报告里对账的口径：整帧 = 明文 + 外层 32 字节）
    lengths = sorted(len(it["info"]["params_plain"]) for it in items)
    assert lengths == [1391, 1431]


def test_member_order_spec_is_stable_within_session(capture):
    """同一会话内两条帧提取出的顺序规格应完全一致（A 节结论的回归）。"""
    specs = []
    for item in verify_real._trial_frames(capture):
        specs.append(M.order_from_real(item["info"]["params_plain"]))
    assert specs[0] == specs[1]
    # 顶层是 (:ext_seq;, tb, ta)；一侧对象是哈希顺序，不是官方写入顺序
    assert specs[0].top_order() == (":ext_seq;", "tb", "ta")
    side_keys = ["id", "lv", "ps", "hs", "pcs", "tsd", "addpi", "bfs", "sq", "cs"]
    assert specs[0].order_of(side_keys) == (
        "sq", "addpi", "hs", "id", "lv", "pcs", "tsd", "bfs", "cs", "ps")


def test_rebuild_both_frames_byte_exact(capture):
    rows = verify_real.trial_rebuild_rows(capture, None)
    assert len(rows) == 2
    for row in rows:
        result = row["results"]["own"]
        assert result["ok"], "帧#%d 重建不一致，首个差异=%d" % (
            row["index"], result.get("diff", -1))
        assert result["len"] == row["frame_len"]
    # 默认顺序（不算成员顺序）必须对不上——否则说明「顺序无关」的结论有问题
    assert all(not row["results"]["default"]["ok"] for row in rows)


def test_leave_one_out_spec_from_first_frame(capture):
    """用第一条帧的顺序规格重建第二条帧（留一）：说明一条样板帧可复用于同会话的其它请求。"""
    rows = verify_real.trial_rebuild_rows(capture, None)
    second = [row for row in rows if "shared" in row["results"]]
    assert len(second) == 1
    assert second[0]["results"]["shared"]["ok"]


def test_session_state_prediction_for_second_frame(capture):
    """第二条帧的 packetNum 由会话常量递推、ext_seq 由 PRNG 种子 + 前值预测。"""
    seeds = verify_real.recover_session_seeds([capture])
    info = seeds.get(capture["name"])
    assert info is not None, "该抓包的 PRNG 种子应能恢复"
    verify_real.annotate_predictions(capture, info)
    rows = verify_real.trial_rebuild_rows(capture, info)
    first = [row for row in rows if row["index"] == 0][0]
    second = [row for row in rows if row["index"] != 0][0]
    # 第一条是抓包起点的帧、且它的 msgId 链首在抓包开始前 → 两值是状态
    assert first["pkt_src"] == "抓包起点（初始状态）"
    assert first["seq_src"].startswith("帧内观测")
    # 第二条两值都是算出来的，并且重建仍逐字节一致
    assert second["pkt_src"] == "由会话常量递推"
    assert second["seq_src"] == "由 PRNG 种子 + 前值预测"
    assert second["results"]["own"]["ok"]
