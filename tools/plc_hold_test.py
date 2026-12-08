"""How long does the PLC keep one ejector coil ON after ONE write, without any refresh?   RUN BY THE OWNER ON THE MACHINE.

    python3 tools/plc_hold_test.py --relay 20 [--seconds 2.0]

The old diagnostics tool says a PLC ladder timer resets the coils ("overrides the Inovance PLC internal ladder timer auto-reset"),
which is why the program writes ON again while a pulse lasts. This writes ONE frame that switches the coil ON, then only READS the
coil every 10 ms and prints when the PLC switches it OFF again. That time is the longest keep-alive interval that is safe
(`relay_keepalive_ms` in pneumatic_config.json, default 50 ms; use about half of the measured time).

SAFETY: the valve of this ejector is OPEN for up to --seconds. Close the air, or make sure nobody is at the nozzles. Machine STOPPED
(the program must not be running: it owns the PLC connection). Only ejectors 1-40; always ends with ALL-OFF.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def measure_hold(out, relay, seconds, poll_s=0.01, clock=time.monotonic, sleep=time.sleep):
    """Switch `relay` ON with one frame (no keep-alive) and poll the coil. Returns (ms until it read OFF or None, reads, error text)."""
    version = out._set_bit(relay, True)
    if not out._wait_sent(version, 1.0):
        return None, 0, "the ON frame was not acknowledged by the PLC"
    t0, reads = clock(), 0
    try:
        while clock() - t0 < seconds:
            seen = out.read_back(relay)
            reads += 1
            if seen is False:
                return (clock() - t0) * 1000.0, reads, ""
            sleep(poll_s)
        return None, reads, ""
    finally:
        out._wait_sent(out._set_bit(relay, False), 1.0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--relay", type=int, required=True)
    ap.add_argument("--seconds", type=float, default=2.0)
    ap.add_argument("--yes", action="store_true", help="do not ask")
    args = ap.parse_args()
    if not 1 <= args.relay <= 40 or not 0.1 <= args.seconds <= 10:
        sys.exit("relay 1-40, seconds 0.1-10")
    if not args.yes and input(f"Ejector {args.relay} will be ON for up to {args.seconds:g} s. Nobody at the nozzles, program closed? [yes/no] ") != "yes":
        sys.exit("cancelled")
    from innovance_plc import InovancePLCController
    from relay_image_output import ImageRelayOutput
    plc = InovancePLCController()
    plc.start()
    out = ImageRelayOutput(plc, is_running=lambda: False, keepalive_s=1e6)           # keep-alive off
    try:
        end = time.time() + 10
        while not out.is_connected() and time.time() < end:
            time.sleep(0.05)
        if not out.is_connected():
            sys.exit("PLC not connected")
        held, reads, error = measure_hold(out, args.relay, args.seconds)
        if error:
            print("ERROR:", error)
        elif held is None:
            print(f"The coil stayed ON for the whole {args.seconds:g} s ({reads} reads): the PLC does NOT reset it. No refresh is needed.")
        else:
            print(f"The PLC switched the coil OFF {held:.0f} ms after the write ({reads} reads). Keep-alive must be shorter: "
                  f"relay_keepalive_ms <= {max(20, int(held / 2))}.")
    finally:
        out.all_ejectors_off()
        out.stop()
        plc.stop()


if __name__ == "__main__":
    main()
