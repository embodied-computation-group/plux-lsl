"""Offline tests for scc1_cable.py and the flow_lsl.py fallback. No hardware, no COM port opened."""

import struct
from types import SimpleNamespace

import pytest

pytest.importorskip("sensirion_shdlc_driver")
import flow_lsl  # noqa: E402
import scc1_cable as sc  # noqa: E402


def buffer_reply(samples, lost=0, remaining=0, nsig=3):
    body = b"".join(struct.pack(">" + "h" * nsig, *s) for s in samples)
    return struct.pack(">IHH", lost, remaining, nsig) + body


REAL_FACTORS = bytes.fromhex("00aaa6a0007e0148f1")   # SFM3019 2033002289 on cable FT52JPPL, 2026-12-01


def test_parse_factors_real_reply():
    scale, offset, unit = sc.parse_factors(REAL_FACTORS)
    assert (scale, offset) == (170.0, -24576.0)
    assert sc.flow_unit_name(unit) == "sl(20)/min"


def test_parse_factors_rejects_bad_crc():
    with pytest.raises(ValueError):
        sc.parse_factors(REAL_FACTORS[:-1] + b"\x00")


def test_factors_request_bytes():
    # address 0x2E, 5 bytes out, 9 back, 1 ms delay, then 0x3661 + arg 0x3608 + its CRC
    assert sc.factors_request().hex() == "2e050900013661" + "3608" + f"{sc.crc8(bytes([0x36, 0x08])):02x}"


def test_parse_real_buffer():
    data = bytes.fromhex("0000000000000003a01511e513ffa00711db13ff")
    lost, remaining, nsig, samples = sc.parse_buffer(data)
    assert (lost, remaining, nsig, len(samples)) == (0, 0, 3, 2)
    c = sc.Scc1Cable.__new__(sc.Scc1Cable)
    c.scale, c.offset = 170.0, -24576.0
    flow, temp = c.convert(samples[0])
    assert abs(flow - 21 / 170) < 1e-9 and abs(temp - 22.905) < 1e-9


def test_parse_buffer():
    lost, remaining, nsig, samples = sc.parse_buffer(buffer_reply([(1, 2, 3), (4, 5, 6)], lost=12, remaining=6))
    assert (lost, remaining, nsig, samples) == (12, 6, 3, [(1, 2, 3), (4, 5, 6)])
    assert sc.parse_buffer(b"") == (0, 0, 0, [])


def test_parse_buffer_bad_length():
    with pytest.raises(sc.ShdlcResponseError):
        sc.parse_buffer(struct.pack(">IHH", 0, 0, 3) + b"\x00" * 4)


def make_cable(replies):
    c = sc.Scc1Cable.__new__(sc.Scc1Cable)
    c.scale, c.offset, c.unit = 170.0, -24576.0, 0x0148
    c.stop_requested = False
    c.n_samples = c.n_gaps = c.n_dropped = c.n_bad_frames = 0
    sent = []

    def cmd(cid, data=b"", timeout=0.1):
        sent.append((cid, bytes(bytearray(data))))
        if cid != 0x36:
            return b""
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    c.cmd = cmd
    return c, sent


class Outlet:
    def __init__(self):
        self.chunks = []

    def push_chunk(self, chunk, ts):
        self.chunks.append((chunk, ts))


def test_run_converts_counts_losses_and_stops():
    zero = -24576            # raw value for 0 slm
    replies = [buffer_reply([(zero, 5000, 0)] * 3),
               buffer_reply([(zero + 170, 5000, 0)] * 2, lost=6),   # one 3-signal sample lost
               sc.ShdlcResponseError("Wrong checksum"),
               buffer_reply([(zero, 5000, 0)] * 10)]
    c, sent = make_cable(replies)
    out = Outlet()
    c.run(out, 500, end_samples=12)
    rows = [r for chunk, _ in out.chunks for r in chunk]
    assert sent[1] == (0x33, struct.pack(">HH", 2, sc.START_AIR))   # 500 Hz -> 2 ms
    assert rows[0][1:] == [0.0, 25.0]
    assert rows[3][0] == 4 and rows[3][1] == 1.0                    # gap of 1 in nSeq, then 1 slm
    assert c.n_bad_frames == 1 and c.n_dropped >= 2
    assert sent[-1][0] == 0x34                                       # stopped at the end


def test_find_ports_matches_usb_name_only(monkeypatch):
    ports = [SimpleNamespace(device="COM9", vid=0x0403, pid=0x6001, serial_number="FT52JPPLA"),
             SimpleNamespace(device="COM4", vid=0x0403, pid=0x6001, serial_number="A9XYZ12A"),
             SimpleNamespace(device="COM10", vid=0x0403, pid=0x7168, serial_number="EKS255ZD4OA")]
    monkeypatch.setattr(sc.list_ports, "comports", lambda: ports)
    monkeypatch.setattr(sc, "usb_names", lambda: {"FT52JPPL": "Sensirion RS485-USB Cable",
                                                  "A9XYZ12": "USB <-> Serial"})
    assert sc.find_ports() == ["COM9"]


def test_flow_lsl_prefers_bridge(monkeypatch):
    bridge = SimpleNamespace(device="COM10", vid=0x0403, pid=0x7168)
    monkeypatch.setattr(flow_lsl.list_ports, "comports", lambda: [bridge])
    monkeypatch.setattr(flow_lsl.scc1_cable, "find_ports", lambda: ["COM9"])
    assert flow_lsl.find_port() == ("COM10", "bridge")


def test_flow_lsl_falls_back_to_cable(monkeypatch):
    monkeypatch.setattr(flow_lsl.list_ports, "comports", lambda: [])
    monkeypatch.setattr(flow_lsl.scc1_cable, "find_ports", lambda: ["COM9"])
    assert flow_lsl.find_port() == ("COM9", "cable")
