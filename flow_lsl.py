"""Stream a Sensirion SFM3019 flow sensor (via SEK-SensorBridge USB) to Lab Streaming Layer.

Usage (from the plux-lsl folder):
    .venv\\Scripts\\python.exe flow_lsl.py               # auto-find the bridge, 1000 Hz
    .venv\\Scripts\\python.exe flow_lsl.py --list        # print bridge, sensor and a 1 s reading, then exit
    .venv\\Scripts\\python.exe flow_lsl.py --port COM10  # skip auto-detection

The SensorBridge samples the sensor on its own clock and buffers the readings,
so samples are evenly spaced even when Windows is busy. Stops cleanly on Ctrl+C.
Channels: nSeq (bridge sample counter, gaps = lost samples), flow (slm, standard
litres per minute at 20 degC), temperature (degC). Needs the SensorBridge driver,
which comes with Sensirion's SEK-ControlCenter installer. ControlCenter must be
closed while this runs, because only one program can hold the port.

Fallback: if no SensorBridge is plugged in, a Sensirion RS485-USB sensor cable with the SFM3019
is used instead (scc1_cable.py). It also samples on its own clock, at whole milliseconds, so
--rate must divide 1000 (1000, 500, 250, 200, 125, 100, ...). The Nonin cable has the same
USB ID, so the cable is recognised by its USB name; don't plug in both.
"""

import argparse
import signal
import sys
import threading
import time

import lsl_quiet  # noqa: F401
import scc1_cable
from pylsl import StreamInfo, StreamOutlet, cf_double64, local_clock
from serial import SerialException
from serial.tools import list_ports
from sensirion_shdlc_driver import ShdlcConnection, ShdlcSerialPort
from sensirion_shdlc_driver.errors import ShdlcDeviceError, ShdlcResponseError
from sensirion_shdlc_sensorbridge import SensorBridgePort, SensorBridgeShdlcDevice
from sensirion_sensorbridge_i2c_sfm.sfm3019.commands import Sfm3019I2cCmdReadMeas
from sensirion_sensorbridge_i2c_sfm.sfm3019.device import Sfm3019I2cSensorBridgeDevice
from sensirion_sensorbridge_i2c_sfm.sfm3019.sfm3019_constants import MeasurementMode

BRIDGE_VID, BRIDGE_PID = 0x0403, 0x7168   # SEK-SensorBridge (FTDI chip, Sensirion product ID)
BAUDRATE = 460800
SFM_ADDRESS = 0x2E
SUPPLY_V = 3.3
I2C_HZ = 400e3
PACKET = 6 + 1   # flow + temp words with CRC, plus the bridge's status byte
MAX_BAD_FRAMES_IN_A_ROW = 5   # corrupted serial frames from the bridge tolerated back to back


def find_port():
    """(port, kind): the SensorBridge if there is one, else a Sensirion RS485-USB cable."""
    ports = [p.device for p in list_ports.comports() if (p.vid, p.pid) == (BRIDGE_VID, BRIDGE_PID)]
    if len(ports) > 1:
        sys.exit(f"More than one SensorBridge found ({', '.join(ports)}). Pick one with --port.")
    if ports:
        return ports[0], "bridge"
    cables = scc1_cable.find_ports()
    if len(cables) > 1:
        sys.exit(f"More than one Sensirion flow cable found ({', '.join(cables)}). Pick one with --port.")
    if cables:
        return cables[0], "cable"
    sys.exit("SensorBridge not found (and no Sensirion RS485-USB flow cable either).\n"
             "  - Is its USB cable plugged in (the bridge LED should be on)?\n"
             "  - Is the SensorBridge driver installed? It comes with SEK-ControlCenter.")


def port_kind(port):
    """Kind of a port given with --port."""
    for p in list_ports.comports():
        if p.device.upper() == port.upper() and (p.vid, p.pid) == (BRIDGE_VID, BRIDGE_PID):
            return "bridge"
    if port.upper() in (c.upper() for c in scc1_cable.find_ports()):
        return "cable"
    sys.exit(f"{port} is neither a SensorBridge nor a Sensirion RS485-USB flow cable.")


class Bridge:
    def __init__(self, port):
        try:
            self.serial = ShdlcSerialPort(port=port, baudrate=BAUDRATE)
        except SerialException as e:
            if "denied" in str(e).lower() or "busy" in str(e).lower():
                sys.exit(f"{port} is in use by another program. Close SEK-ControlCenter "
                         "(or any other flow recording) and try again.")
            raise
        self.dev = SensorBridgeShdlcDevice(ShdlcConnection(self.serial), slave_address=0)
        self.port = port
        self.bridge_port = None
        self.sfm = None
        self.handle = None
        self.stop_requested = False
        self.n_samples = 0
        self.n_gaps = 0
        self.n_dropped = 0
        self.n_bad_frames = 0

    def close(self):
        try:
            self.dev.stop_repeated_i2c_transceive()
            if self.sfm is not None:
                self.sfm.stop_continuous_measurement()
            for p in (SensorBridgePort.ONE, SensorBridgePort.TWO):
                self.dev.switch_supply_off(p)
        except Exception:
            pass   # bridge unplugged or already closed
        self.serial.close()

    def connect(self):
        """Power both bridge ports, find the SFM3019 and start it measuring air."""
        self.dev.stop_repeated_i2c_transceive()   # left running if a previous run crashed
        for p in (SensorBridgePort.ONE, SensorBridgePort.TWO):
            self.dev.set_i2c_frequency(p, frequency=I2C_HZ)
            self.dev.set_supply_voltage(p, voltage=SUPPLY_V)
            self.dev.switch_supply_on(p)
        time.sleep(0.1)
        for p in (SensorBridgePort.ONE, SensorBridgePort.TWO):
            if SFM_ADDRESS in self.dev.scan_i2c(p):
                self.bridge_port = p
            else:
                self.dev.switch_supply_off(p)
        if self.bridge_port is None:
            sys.exit("SensorBridge found, but no flow sensor on either of its ports.\n"
                     "  - Check the sensor cable is pushed fully into the bridge.")
        self.sfm = Sfm3019I2cSensorBridgeDevice(self.dev, self.bridge_port, SFM_ADDRESS)
        product, serial = self.sfm.read_product_identifier_and_serial_number()
        self.sfm.initialize_sensor(MeasurementMode.Air)
        self.sfm.start_continuous_measurement(MeasurementMode.Air)
        time.sleep(0.05)
        return {
            "bridge_serial": self.dev.get_serial_number(),
            "bridge_version": str(self.dev.get_version()),
            "bridge_port": 1 if self.bridge_port == SensorBridgePort.ONE else 2,
            "sensor_product_id": f"{product:08X}",
            "sensor_serial": str(serial),
            "flow_unit": self.sfm.flow_unit,
            "gas": "air",
            "connection": "SEK-SensorBridge",
        }

    def read_once(self, seconds):
        """Software-polled reading for --list. Returns (mean, sd, temp)."""
        flows, temp = [], None
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < seconds:
            flow, temp = self.sfm.read_continuous_measurement()
            flows.append(flow)
        mean = sum(flows) / len(flows)
        sd = (sum((f - mean) ** 2 for f in flows) / len(flows)) ** 0.5
        return mean, sd, temp

    def run(self, outlet, rate, end_samples=None):
        """Acquire on the bridge clock and push chunks until a stop condition."""
        cmd = Sfm3019I2cCmdReadMeas()

        def start():
            self.dev.stop_repeated_i2c_transceive()
            return self.dev.start_repeated_i2c_transceive(
                self.bridge_port, int(1e6 / rate), SFM_ADDRESS, b"", PACKET - 1, 1000)

        self.handle = start()
        restarts = 0
        bad_in_a_row = 0
        seq = 0
        t_start = t_report = time.perf_counter()
        t_last = local_clock()
        while not self.stop_requested:
            # The bridge answers with every sample taken up to this request, so the
            # request time stamps the newest sample. One read takes ~20 ms (FTDI latency).
            t_req = local_clock()
            try:
                buf = self.dev.read_buffer(self.handle)
            except ShdlcResponseError as e:
                # A corrupted serial frame ("Wrong checksum", seen in the field after ~35 s of clean
                # streaming): the samples in it are lost. Leave a gap in nSeq the size of the time
                # since the last good read, restart the sampling to resynchronise, and go on; only
                # several bad frames in a row stop the stream.
                bad_in_a_row += 1
                self.n_bad_frames += 1
                if bad_in_a_row > MAX_BAD_FRAMES_IN_A_ROW:
                    raise
                missed = max(1, round((t_req - t_last) * rate))
                self.n_gaps += 1
                self.n_dropped += missed
                seq += missed
                print(f"Bad frame from the bridge ({e}); about {missed} samples lost; restarting the sampling.",
                      flush=True)
                time.sleep(0.05)
                self.handle = start()
                t_last = local_clock()
                continue
            except ShdlcDeviceError as e:
                # Seen once right after the bridge was re-plugged: the first read was
                # refused ("parameter out of range"). Restarting the sampling fixed it.
                if self.n_samples or restarts >= 2:
                    raise
                restarts += 1
                print(f"Bridge refused the first read ({e}); restarting the sampling.", flush=True)
                time.sleep(0.2)
                self.handle = start()
                continue
            bad_in_a_row = 0
            t_last = t_req
            lost = buf.lost_bytes // PACKET
            if lost:
                self.n_gaps += 1
                self.n_dropped += lost
                seq += lost
            chunk = []
            for v in buf.values:
                try:
                    if v.error:
                        raise v.error
                    flow, temp = self.sfm._convert_measurement_data(cmd.interpret_response(v.data))
                    chunk.append([seq, flow, temp])
                except Exception:
                    self.n_gaps += 1   # I2C or CRC error: leave a gap in nSeq
                    self.n_dropped += 1
                seq += 1
            if chunk:
                outlet.push_chunk(chunk, t_req)
                self.n_samples += len(chunk)

            now = time.perf_counter()
            if now - t_report >= 5:
                t_report = now
                print(f"  {self.n_samples:>9} samples  {self.n_samples / (now - t_start):7.1f} Hz  "
                      f"gaps {self.n_gaps}  dropped {self.n_dropped}  flow {chunk[-1][1] if chunk else float('nan'):6.2f} slm",
                      flush=True)
            if end_samples is not None and seq >= end_samples:
                break


def make_outlet(rate, info_props):
    info = StreamInfo("Flow", "Airflow", 3, rate, cf_double64, "flow-" + info_props["sensor_serial"])
    desc = info.desc()
    desc.append_child_value("manufacturer", "Sensirion")
    acq = desc.append_child("acquisition")
    acq.append_child_value("device", "SFM3019 via " + info_props["connection"])
    acq.append_child_value("i2c_address", f"0x{SFM_ADDRESS:02X}")
    for key, value in info_props.items():
        acq.append_child_value(key, str(value))
    chans = desc.append_child("channels")
    for label, kind, unit in (("nSeq", "counter", "samples"), ("flow", "FLOW", "slm"), ("temp", "TEMP", "degC")):
        ch = chans.append_child("channel")
        ch.append_child_value("label", label)
        ch.append_child_value("type", kind)
        ch.append_child_value("unit", unit)
    return StreamOutlet(info, chunk_size=0, max_buffered=360)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="SensorBridge or flow cable COM port (default: auto-detect)")
    ap.add_argument("--rate", type=int, default=1000, help="sampling rate in Hz (default 1000, max 1000)")
    ap.add_argument("--duration", type=float, help="stop after this many seconds (default: until Ctrl+C)")
    ap.add_argument("--stop-on-eof", action="store_true", help="also stop when stdin closes (used by physio_app.py)")
    ap.add_argument("--list", action="store_true", help="print bridge, sensor and a 1 s reading, then exit")
    args = ap.parse_args()
    if not 1 <= args.rate <= 1000:
        sys.exit("--rate must be between 1 and 1000 Hz (above 1000 the bridge can't keep up reliably)")

    port, kind = (args.port, port_kind(args.port)) if args.port else find_port()
    if kind == "cable" and 1000 % args.rate:
        sys.exit("--rate must divide 1000 with the flow cable (1000, 500, 250, 200, 125, 100, ...)")
    name = "SensorBridge" if kind == "bridge" else "Sensirion flow cable"
    print(f"Connecting to {name} on {port} ...", flush=True)
    bridge = Bridge(port) if kind == "bridge" else scc1_cable.Scc1Cable(port)
    try:
        props = bridge.connect()
        print(f"{name}: serial {props['bridge_serial']}, {props['bridge_version']}")
        where = f" on bridge port {props['bridge_port']}" if kind == "bridge" else ""
        print(f"Sensor: SFM3019 serial {props['sensor_serial']}{where}, unit {props['flow_unit']}")
        if args.list:
            mean, sd, temp = bridge.read_once(1.0)
            print(f"1 s reading: flow {mean:.3f} +/- {sd:.3f} slm, temperature {temp:.1f} degC")
            if abs(mean) > 0.5:
                print("Note: flow is not zero. Fine if someone is breathing through the circuit; "
                      "otherwise check for a draught or air source at the inlet.")
            return

        outlet = make_outlet(args.rate, props)
        signal.signal(signal.SIGINT, lambda *_: setattr(bridge, "stop_requested", True))
        if args.stop_on_eof:
            def wait_for_eof():
                sys.stdin.read()
                bridge.stop_requested = True
            threading.Thread(target=wait_for_eof, daemon=True).start()

        print(f"Streaming LSL 'Flow' at {args.rate} Hz. Ctrl+C to stop.", flush=True)
        end = int(args.duration * args.rate) if args.duration else None
        try:
            bridge.run(outlet, args.rate, end)
        except SerialException:
            sys.exit(f"Lost the {name} (USB unplugged?). Recording of flow stopped.")
        print(f"Stopped: {bridge.n_samples} samples, {bridge.n_gaps} gaps, {bridge.n_dropped} dropped.")
    finally:
        bridge.close()


if __name__ == "__main__":
    main()
