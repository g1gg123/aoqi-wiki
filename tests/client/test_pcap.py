import struct

import pytest

from aoqi_client.pcap import PcapError, iter_packets, server_streams, tcp_streams
from tests.client.netbuild import _block, ether, ip_tcp, pcapng, server_segments

DATA = bytes(range(256)) * 4


def test_iter_packets_linktype_and_timestamp():
    f = ether(ip_tcp("1.2.3.4", "5.6.7.8", 8000, 1, 0, b"x"))
    pk = list(iter_packets(pcapng([f], ts_us=1500000)))
    assert pk == [(1, 1.5, f)]


def test_iter_packets_tsresol_option():
    # IDB 带 if_tsresol=9（纳秒）
    opts = struct.pack("<HHB3x", 9, 1, 9) + struct.pack("<HH", 0, 0)
    data = _block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    data += _block(1, struct.pack("<HHI", 1, 0, 0) + opts)
    data += _block(6, struct.pack("<IIIII", 0, 0, 2000000000, 1, 1) + b"z")
    assert list(iter_packets(data)) == [(1, 2.0, b"z")]


def test_bad_header():
    with pytest.raises(PcapError, match="pcapng"):
        list(iter_packets(b"\xd4\xc3\xb2\xa1" + b"\x00" * 20))


def test_truncated_tail_keeps_earlier_packets():
    f = ether(ip_tcp("1.2.3.4", "5.6.7.8", 8000, 1, 0, b"x"))
    data = pcapng([f, f])
    assert len(list(iter_packets(data[:-10]))) == 1


def test_reassemble_in_order():
    s = server_streams(pcapng(server_segments(DATA, 100)))
    assert len(s) == 1 and s[0].data == DATA and s[0].gaps == []
    assert s[0].key == ("111.231.140.105", 8000, "192.168.3.8", 63527)
    assert s[0].first_ts == pytest.approx(1790863110.0)


def test_duplicates_and_out_of_order():
    segs = server_segments(DATA, 100)
    frames = [segs[2], segs[0], segs[0], segs[1], segs[2]] + segs[3:] + [segs[5]]
    s = server_streams(pcapng(frames))[0]
    assert s.data == DATA and s.gaps == []


def test_gap_recorded_and_zero_filled():
    segs = server_segments(DATA, 100)
    del segs[3]
    s = server_streams(pcapng(segs))[0]
    assert s.gaps == [(300, 400)]
    assert s.data[300:400] == b"\x00" * 100 and s.data[400:] == DATA[400:]


def test_sequence_wraparound():
    s = server_streams(pcapng(server_segments(DATA, 100, seq=0xFFFFFF00)))[0]
    assert s.data == DATA


def test_raw_ip_linktype_and_vlan():
    raw = ip_tcp("111.231.140.105", "10.0.0.2", 8000, 5, 7, b"abc")
    assert server_streams(pcapng([raw], linktype=101))[0].data == b"abc"
    vlan = b"\x00" * 12 + b"\x81\x00\x00\x01\x08\x00" + raw
    assert server_streams(pcapng([vlan]))[0].data == b"abc"


def test_ethernet_padding_ignored():
    f = ether(ip_tcp("111.231.140.105", "10.0.0.2", 8000, 5, 7, b"ab")) + b"\x00" * 6
    assert server_streams(pcapng([f]))[0].data == b"ab"


def test_upstream_and_other_ports_filtered():
    up = ether(ip_tcp("192.168.3.8", "111.231.140.105", 63527, 8000, 1, b"up"))
    other = ether(ip_tcp("1.1.1.1", "192.168.3.8", 443, 2, 1, b"tls"))
    down = ether(ip_tcp("111.231.140.105", "192.168.3.8", 8000, 63527, 1, b"down"))
    data = pcapng([up, other, down])
    assert len(tcp_streams(data)) == 3
    assert [s.data for s in server_streams(data)] == [b"down"]


def test_server_streams_supports_multi_port_for_air_aoqi():
    down_8000 = ether(ip_tcp("111.231.140.105", "192.168.3.8", 8000, 63527, 1, b"my"))
    down_8001 = ether(ip_tcp("124.222.112.146", "192.168.3.8", 8001, 61695, 1, b"air"))
    other = ether(ip_tcp("1.1.1.1", "192.168.3.8", 443, 2, 1, b"tls"))
    data = pcapng([down_8000, down_8001, other])
    assert [s.data for s in server_streams(data, port=(8000, 8001))] == [b"my", b"air"]
    assert [s.data for s in server_streams(data, port=8001)] == [b"air"]
