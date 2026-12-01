"""SFM3019 flow sensor on a Sensirion RS485-USB sensor cable (SCC1 family), as a fallback for the SensorBridge.

The cable is an FTDI FT232R with the generic FTDI ID (USB 0403:6001), the same ID as the Nonin
pulse oximeter's cable, so it is told apart by its USB name, "Sensirion RS485-USB Cable".

The cable runs the sensor in its "SF06" mode (sensor type 3, cable firmware 1.7 or later): it
samples the sensor on its own clock at a whole number of milliseconds and buffers the readings,
like the SensorBridge does. SHDLC commands used (from Sensirion's sensirion-uart-scc1 2.0.0):
  0x23 sensor voltage (0 = 3.3 V)   0x24 sensor type (3 = SF06)   0x50 product id + serial (ASCII hex)
  0x25 sensor I2C address (0x2E)    0x2A raw I2C transfer         0x33 start continuous   0x34 stop
  0x36 read buffer: u32 lost bytes, u16 bytes remaining, u16 signals per sample, then i16 values
Same interface as flow_lsl.Bridge: connect(), read_once(), run(), close().

Bench-tested 2026-12-01 on CB-STIM-01: cable FT52JPPL (firmware 1.8) + SFM3019 2033002289, 1000 Hz for
90 s with breathing, 0 gaps. Signals per sample: flow, temperature, status. Run scc1_probe.py on a new cable.
"""

import struct
import subprocess
import sys
import time

from pylsl import local_clock
from serial import SerialException
from serial.tools import list_ports
from sensirion_shdlc_driver import ShdlcConnection, ShdlcDevice, ShdlcSerialPort
from sensirion_shdlc_driver.command import ShdlcCommand
from sensirion_shdlc_driver.errors import ShdlcDeviceError, ShdlcResponseError
from sensirion_sensorbridge_i2c_sfm.sfm3019.sfm3019_constants import FLOW_TIME_BASE, FLOW_UNIT, FLOW_UNIT_PREFIX

CABLE_VID, CABLE_PID = 0x0403, 0x6001
CABLE_USB_NAME = "Sensirion RS485-USB Cable"
BAUDRATE = 115200
SENSOR_TYPE_SF06 = 3
VOLTAGE_3V3 = 0
SFM_ADDRESS = 0x2E            # SFM3019 I2C address
START_AIR = 0x3608           # SFM3019 "start continuous measurement, air"
MAX_BAD_FRAMES_IN_A_ROW = 5


def usb_names():
    """{FTDI USB serial: USB name} for every FTDI 0403:6001 device, from Windows."""
    ps = ("Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB\\VID_0403&PID_6001\\*' } | "
          "ForEach-Object { $n = (Get-PnpDeviceProperty -InstanceId $_.InstanceId "
          "-KeyName DEVPKEY_Device_BusReportedDeviceDesc).Data; \"$($_.InstanceId.Split('\\')[-1])`t$n\" }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                             capture_output=True, text=True, timeout=30,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout  # no console flash
    except (OSError, subprocess.SubprocessError):
        return {}
    names = {}
    for line in out.splitlines():
        if "\t" in line:
            serial, name = line.split("\t", 1)
            names[serial.strip().upper()] = name.strip()
    return names


def find_ports():
    """COM ports of Sensirion RS485-USB cables. Never matches the Nonin cable."""
    names = usb_names()
    found = []
    for p in list_ports.comports():
        if (p.vid, p.pid) != (CABLE_VID, CABLE_PID) or not p.serial_number:
            continue
        # The COM port's serial is the USB serial plus a channel letter (FT52JPPL -> FT52JPPLA).
        sn = p.serial_number.upper()
        name = names.get(sn) or names.get(sn[:-1], "")
        if name == CABLE_USB_NAME:
            found.append(p.device)
    return found


def flow_unit_name(word):
    """SFM3019 unit word -> e.g. 'slm' style text, or None if it doesn't decode."""
    try:
        return "{}{}{}".format(FLOW_UNIT_PREFIX[word & 0xF], FLOW_UNIT[word >> 8 & 0xF], FLOW_TIME_BASE[word >> 4 & 0xF])
    except KeyError:
        return None


def crc8(data):
    """Sensirion I2C word CRC (poly 0x31, init 0xFF)."""
    crc = 0xFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def factors_request():
    """SHDLC 0x2A payload: I2C command 0x3661 "read scale, offset, unit" for the air measurement.
    Layout (as in sensirion-uart-scc1's Scc1I2cTransceiver): address, tx size, rx size, u16 read delay ms, tx."""
    arg = struct.pack(">H", START_AIR)
    tx = bytes([0x36, 0x61]) + arg + bytes([crc8(arg)])
    return struct.pack(">BBBH", SFM_ADDRESS, len(tx), 9, 1) + tx


def parse_factors(data):
    """I2C reply to 0x3661 (3 words, each + CRC) -> (scale, offset, unit word).

    The cable's own "unit and scale" command (0x53) answers SHDLC error 33 with the SFM3019
    (firmware 1.8, tested 2026-12-01), so the sensor is asked directly over I2C.
    """
    if len(data) != 9:
        raise ValueError(f"unit/scale reply has {len(data)} bytes, expected 9")
    words = []
    for i in range(0, 9, 3):
        if crc8(data[i:i + 2]) != data[i + 2]:
            raise ValueError(f"unit/scale reply has a bad CRC: {data.hex()}")
        words.append(data[i:i + 2])
    scale, offset = struct.unpack(">h", words[0])[0], struct.unpack(">h", words[1])[0]
    unit = struct.unpack(">H", words[2])[0]
    if scale <= 0 or not flow_unit_name(unit):
        raise ValueError(f"unit/scale reply not understood: {data.hex()}")
    return float(scale), float(offset), unit


def parse_buffer(data):
    """Reply of 0x36 -> (lost bytes, bytes remaining, signals per sample, [samples])."""
    if not data:
        return 0, 0, 0, []
    lost, remaining, nsig = struct.unpack(">IHH", data[:8])
    body = data[8:]
    if nsig == 0 or len(body) % (2 * nsig):
        raise ShdlcResponseError(f"buffer reply of {len(data)} bytes doesn't split into {nsig}-signal samples")
    values = struct.unpack(">" + "h" * (len(body) // 2), body)
    return lost, remaining, nsig, [values[i:i + nsig] for i in range(0, len(values), nsig)]


class Scc1Cable:
    def __init__(self, port):
        try:
            self.serial = ShdlcSerialPort(port=port, baudrate=BAUDRATE)
        except SerialException as e:
            if "denied" in str(e).lower() or "busy" in str(e).lower():
                sys.exit(f"{port} is in use by another program. Close SEK-ControlCenter "
                         "(or any other flow recording) and try again.")
            raise
        self.dev = ShdlcDevice(ShdlcConnection(self.serial), slave_address=0)
        self.port = port
        self.scale = self.offset = self.unit = None
        self.measuring = False
        self.stop_requested = False
        self.n_samples = self.n_gaps = self.n_dropped = self.n_bad_frames = 0

    def cmd(self, cid, data=b"", timeout=0.1):
        return self.dev.execute(ShdlcCommand(id=cid, data=data, max_response_time=timeout)) or b""

    def close(self):
        try:
            self.cmd(0x34)
        except Exception:
            pass   # cable unplugged or already closed
        self.serial.close()

    def connect(self):
        """Check the cable, put it in SF06 mode at 3.3 V, read the sensor's identity and scaling."""
        version = self.dev.get_version()
        cable_serial = self.dev.get_serial_number()
        try:
            self.cmd(0x34)   # stop a measurement left running by a crashed run
        except ShdlcDeviceError:
            pass
        if self.cmd(0x23)[:1] != bytes([VOLTAGE_3V3]):
            self.cmd(0x23, [VOLTAGE_3V3])   # the SensorBridge runs the SFM3019 at 3.3 V too
            time.sleep(0.1)
        if self.cmd(0x24)[:1] != bytes([SENSOR_TYPE_SF06]):
            fw = version.firmware
            if (fw.major, fw.minor) < (1, 7):
                sys.exit(f"Flow cable firmware {fw.major}.{fw.minor} is too old for the SFM3019 "
                         "(needs 1.7 or later; update it with Sensirion's firmware updater).")
            self.cmd(0x24, [SENSOR_TYPE_SF06])   # stored in the cable
            time.sleep(0.1)
        if self.cmd(0x25)[:1] != bytes([SFM_ADDRESS]):
            # Stored in the cable. Cables from other kits come set for other sensors (one had 0x25),
            # and then every sensor command fails with SHDLC error 33.
            self.cmd(0x25, [SFM_ADDRESS])
            time.sleep(0.1)
        ident = self.cmd(0x50).rstrip(b"\x00").decode("ascii", "replace")
        if len(ident) < 9:
            sys.exit("Flow cable found, but no flow sensor answers.\n"
                     "  - Check the sensor is plugged firmly into the cable.")
        product, serial = int(ident[:8], 16), int(ident[8:], 16)
        self.cmd(0x34)   # the sensor must be idle to answer 0x3661
        self.scale, self.offset, self.unit = parse_factors(self.cmd(0x2A, factors_request(), timeout=0.2))
        return {
            "bridge_serial": cable_serial,
            "bridge_version": str(version),
            "bridge_port": 0,
            "sensor_product_id": f"{product:08X}",
            "sensor_serial": str(serial),
            "flow_unit": flow_unit_name(self.unit),
            "gas": "air",
            "connection": "Sensirion RS485-USB cable",
        }

    def convert(self, sample):
        flow = (sample[0] - self.offset) / self.scale
        temp = sample[1] / 200.0 if len(sample) > 1 else float("nan")
        return flow, temp

    def start(self, interval_ms):
        try:
            self.cmd(0x34)
        except ShdlcDeviceError:
            pass
        self.cmd(0x33, struct.pack(">HH", interval_ms, START_AIR))
        time.sleep(0.015)
        self.measuring = True

    def read_once(self, seconds):
        """Short reading for --list. Returns (mean, sd, temp)."""
        self.start(2)
        flows, temp = [], float("nan")
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < seconds:
            for s in parse_buffer(self.cmd(0x36, [SENSOR_TYPE_SF06]))[3]:
                flow, temp = self.convert(s)
                flows.append(flow)
        self.cmd(0x34)
        if not flows:
            sys.exit("Flow cable sent no samples in 1 s.")
        mean = sum(flows) / len(flows)
        sd = (sum((f - mean) ** 2 for f in flows) / len(flows)) ** 0.5
        return mean, sd, temp

    def run(self, outlet, rate, end_samples=None):
        """Acquire on the cable clock and push chunks until a stop condition."""
        interval_ms = 1000 // rate
        self.start(interval_ms)
        bad_in_a_row = 0
        seq = 0
        t_start = t_report = time.perf_counter()
        t_last = local_clock()
        while not self.stop_requested:
            t_req = local_clock()
            try:
                lost, remaining, nsig, samples = parse_buffer(self.cmd(0x36, [SENSOR_TYPE_SF06]))
            except ShdlcResponseError as e:
                bad_in_a_row += 1
                self.n_bad_frames += 1
                if bad_in_a_row > MAX_BAD_FRAMES_IN_A_ROW:
                    raise
                missed = max(1, round((t_req - t_last) * rate))
                self.n_gaps += 1
                self.n_dropped += missed
                seq += missed
                print(f"Bad frame from the flow cable ({e}); about {missed} samples lost; restarting the sampling.",
                      flush=True)
                time.sleep(0.05)
                self.start(interval_ms)
                t_last = local_clock()
                continue
            bad_in_a_row = 0
            t_last = t_req
            if lost and nsig:
                # Assumed per read, as on the SensorBridge (never non-zero in the bench test).
                n = lost // (2 * nsig)
                self.n_gaps += 1
                self.n_dropped += n
                seq += n
            chunk = []
            for s in samples:
                flow, temp = self.convert(s)
                chunk.append([seq, flow, temp])
                seq += 1
            if chunk:
                # Samples still waiting in the cable are newer than the last one in this chunk.
                newest = t_req - (remaining // (2 * nsig)) / rate if nsig else t_req
                outlet.push_chunk(chunk, newest)
                self.n_samples += len(chunk)
            now = time.perf_counter()
            if now - t_report >= 5:
                t_report = now
                print(f"  {self.n_samples:>9} samples  {self.n_samples / (now - t_start):7.1f} Hz  "
                      f"gaps {self.n_gaps}  dropped {self.n_dropped}  "
                      f"flow {chunk[-1][1] if chunk else float('nan'):6.2f} slm", flush=True)
            if end_samples is not None and seq >= end_samples:
                break
        self.cmd(0x34)
