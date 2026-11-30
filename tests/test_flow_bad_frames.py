"""flow_lsl.Bridge.run survives single corrupted serial frames from the SensorBridge.

Field finding (30 Nov 2026): after ~35 s of clean streaming, read_buffer raised
ShdlcResponseError "Wrong checksum" (one corrupted frame on the USB-serial link) and the
whole Flow stream died during an RRST step. A bad frame now costs a gap, not the stream.
The tests drive run() with a fake bridge: no hardware, no LSL outlet."""

import types

import pytest

pytest.importorskip("sensirion_shdlc_driver")
import flow_lsl  # noqa: E402
from sensirion_shdlc_driver.errors import ShdlcResponseError  # noqa: E402


class FakeDev:
    """read_buffer returns the scripted results in order: a list of values, or an exception."""

    def __init__(self, script, bridge):
        self.script = list(script)
        self.bridge = bridge
        self.starts = 0

    def stop_repeated_i2c_transceive(self):
        pass

    def start_repeated_i2c_transceive(self, *args):
        self.starts += 1
        return "handle"

    def read_buffer(self, handle):
        if not self.script:
            self.bridge.stop_requested = True
            return types.SimpleNamespace(lost_bytes=0, values=[])
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return types.SimpleNamespace(lost_bytes=0, values=[types.SimpleNamespace(error=None, data=b"x")] * item)


class Outlet:
    def __init__(self):
        self.samples = []

    def push_chunk(self, chunk, t):
        self.samples.extend(chunk)


def make_bridge(script):
    b = flow_lsl.Bridge.__new__(flow_lsl.Bridge)
    b.stop_requested, b.n_samples, b.n_gaps, b.n_dropped, b.n_bad_frames = False, 0, 0, 0, 0
    b.bridge_port, b.handle = None, None
    b.sfm = types.SimpleNamespace(_convert_measurement_data=lambda raw: (1.0, 25.0))
    b.dev = FakeDev(script, b)
    return b


@pytest.fixture(autouse=True)
def fake_cmd(monkeypatch):
    monkeypatch.setattr(flow_lsl, "Sfm3019I2cCmdReadMeas",
                        lambda: types.SimpleNamespace(interpret_response=lambda data: data))


def bad():
    return ShdlcResponseError("Invalid data received from the SHDLC device: Wrong checksum.")


def test_one_bad_frame_leaves_a_gap_and_streaming_goes_on():
    b = make_bridge([20, bad(), 20])
    out = Outlet()
    b.run(out, rate=1000)
    assert b.n_samples == 40 and len(out.samples) == 40
    assert b.n_gaps == 1 and b.n_bad_frames == 1
    seqs = [s[0] for s in out.samples]
    assert seqs[:20] == list(range(20)) and seqs[20] > 19   # nSeq jumps over the lost samples


def test_sampling_restarts_after_a_bad_frame():
    b = make_bridge([20, bad(), 20])
    b.run(Outlet(), rate=1000)
    assert b.dev.starts == 2     # initial start + one restart to resynchronise


def test_many_bad_frames_in_a_row_still_stop_the_stream():
    b = make_bridge([20] + [bad() for _ in range(flow_lsl.MAX_BAD_FRAMES_IN_A_ROW + 1)])
    with pytest.raises(ShdlcResponseError):
        b.run(Outlet(), rate=1000)


def test_bad_frames_separated_by_good_reads_never_add_up():
    script = []
    for _ in range(flow_lsl.MAX_BAD_FRAMES_IN_A_ROW + 3):
        script += [10, bad()]
    b = make_bridge(script + [10])
    b.run(Outlet(), rate=1000)
    assert b.n_bad_frames == flow_lsl.MAX_BAD_FRAMES_IN_A_ROW + 3
