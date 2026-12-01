"""Check what a Sensirion RS485-USB cable with an SFM3019 can do, before trusting scc1_cable.py.

    .venv\\Scripts\\python.exe scc1_probe.py              # find the cable, read its settings (changes nothing)
    .venv\\Scripts\\python.exe scc1_probe.py --measure    # also set 3.3 V + SF06 mode, then test sampling rates

Leave the sensor in still air (nobody breathing through it) for --measure: the flow should read about 0.
Copy the whole output back; it settles each CHECK in scc1_cable.py.
"""

import argparse
import struct
import sys
import time

import scc1_cable as sc
from sensirion_shdlc_driver.errors import ShdlcError


def show(label, fn):
    try:
        value = fn()
    except ShdlcError as e:
        value = f"ERROR {e}"
    print(f"  {label:<34} {value}")
    return value


def raw(cable, cid, data=b""):
    return lambda: (cable.cmd(cid, data) or b"").hex() or "(empty)"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="COM port (default: find the cable by its USB name)")
    ap.add_argument("--measure", action="store_true", help="set up the cable and test sampling")
    args = ap.parse_args()

    names = sc.usb_names()
    print("FTDI 0403:6001 devices:", names or "none")
    ports = [args.port] if args.port else sc.find_ports()
    print("Sensirion cables:", ports or "none")
    if len(ports) != 1:
        sys.exit("Need exactly one cable (or --port).")

    c = sc.Scc1Cable(ports[0])
    try:
        print("Cable (read only):")
        show("version", lambda: str(c.dev.get_version()))
        show("serial", c.dev.get_serial_number)
        show("product name", c.dev.get_product_name)
        show("0x23 sensor voltage (0=3.3 V)", raw(c, 0x23))
        show("0x24 sensor type (3=SF06)", raw(c, 0x24))
        show("0x25 sensor I2C address", raw(c, 0x25))
        show("0x26 measured voltage (mV)", lambda: struct.unpack(">H", c.cmd(0x26)[:2])[0])
        show("0x33 continuous status", raw(c, 0x33))
        show("0x50 sensor id (ascii)", lambda: c.cmd(0x50).rstrip(b"\x00").decode("ascii", "replace"))
        show("0x2A I2C 0x3661 scale/offset/unit", raw(c, 0x2A, sc.factors_request()))
        if not args.measure:
            print("Read only: nothing changed. Run again with --measure to test sampling.")
            return

        print("Setup (stores sensor type 3 in the cable if it isn't already):")
        props = c.connect()
        for k, v in props.items():
            print(f"  {k:<34} {v}")
        print(f"  scale {c.scale}  offset {c.offset}  unit word 0x{c.unit:04X}")

        print("Sampling tests (3 s each, still air):")
        for interval in (10, 5, 2, 1):
            c.start(interval)
            t0 = time.perf_counter()
            n, reads, losts, nsigs, flows, temps, first = 0, 0, [], set(), [], [], None
            while time.perf_counter() - t0 < 3:
                lost, remaining, nsig, samples = sc.parse_buffer(c.cmd(0x36, [sc.SENSOR_TYPE_SF06]))
                reads += 1
                losts.append(lost)
                if nsig:
                    nsigs.add(nsig)
                for s in samples:
                    first = first or s
                    f, t = c.convert(s)
                    flows.append(f)
                    temps.append(t)
                n += len(samples)
            c.cmd(0x34)
            dt = time.perf_counter() - t0
            mean = sum(flows) / len(flows) if flows else float("nan")
            print(f"  {interval:>2} ms: {n / dt:7.1f} samples/s (expect {1000 / interval:.0f}), {reads} reads, "
                  f"signals {sorted(nsigs)}, first raw {first}, flow {mean:+.3f}, "
                  f"temp {temps[-1] if temps else float('nan'):.1f} C, lost bytes per read {losts[:8]}...{losts[-3:]}")
    finally:
        c.close()


if __name__ == "__main__":
    main()
