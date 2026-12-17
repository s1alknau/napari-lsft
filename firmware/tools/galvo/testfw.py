#!/usr/bin/env python3
"""Bench test for the UC2 galvo board running ../galvo_test/ firmware.

That firmware does nothing but put a number on the MCP4822, so anything you
see here is the analogue chain: board output stage, cable, driver, scanner.

    python galvo_test.py --port COM7 steps          # staircase, multimeter-paced
    python galvo_test.py --port COM7 tri            # slow triangle
    python galvo_test.py --port COM7 shell          # type commands yourself

`steps` is the one to reach for first. It holds each commanded position long
enough to put a meter on it, and prints what you should be reading:

    Signaleingang + gegen -   follows the commanded voltage -> command arrives
    MOT+ gegen MOT-           small and position-dependent  -> servo is holding
                              large and constant            -> servo is fighting

Needs only pyserial. The scanner input limit (+/-5 V) is enforced by the
firmware, so nothing here can ask for more than the mirror has.
"""
from __future__ import annotations

import argparse
import sys
import time

try:
    import serial
except ImportError:  # pragma: no cover - dependency hint
    sys.exit("pyserial fehlt.  pip install pyserial")

#: Only spent if the board does not answer: the port is opened with DTR/RTS held
#: low, so it should not reset (the S3 resets when RTS is set while DTR is clear).
BOOT_DELAY = 2.0


class TestFirmware:
    """Line protocol of ../galvo_test/src/main.cpp."""

    def __init__(self, port: str, baudrate: int = 115200, quiet: bool = False):
        self.quiet = quiet
        self._serial = serial.Serial()
        self._serial.port, self._serial.baudrate = port, baudrate
        self._serial.timeout = 0.3
        self._serial.dtr = False
        self._serial.rts = False
        self._serial.open()
        self._serial.reset_input_buffer()
        if not self.send("status"):           # still booting: wait once, ask again
            time.sleep(BOOT_DELAY)
            self._serial.reset_input_buffer()

    def send(self, line: str, settle: float = 0.15) -> list[str]:
        """Send one command and return whatever the board printed back."""
        self._serial.write((line + "\n").encode())
        deadline = time.time() + settle
        out = []
        while time.time() < deadline:
            reply = self._serial.readline().decode("utf-8", "replace").strip()
            if reply:
                out.append(reply)
                deadline = time.time() + settle
        if not self.quiet:
            for reply in out:
                print(f"      | {reply}")
        return out

    def close(self):
        try:
            self.send("stop")
        finally:
            self._serial.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def run_steps(fw: TestFirmware, axis: str, volts: float, hold: float):
    """Hold a staircase, pausing long enough to measure each step."""
    sequence = (0.0, +volts, 0.0, -volts, 0.0)
    print(f"\nTreppe auf {axis.upper()}: {len(sequence)} Stufen zu je {hold:.0f} s")
    print("  Messen:  Signaleingang + gegen -    -> muss dem Soll folgen")
    print("           MOT+ gegen MOT-            -> soll KLEIN sein\n")
    for i, v in enumerate(sequence, 1):
        print(f"  [{i}/{len(sequence)}]  Soll {v:+.2f} V   -- {hold:.0f} s --",
              flush=True)
        fw.send(f"v {axis} {v:.3f}")
        time.sleep(hold)
    print("\nfertig")


def run_triangle(fw: TestFirmware, axis: str, volts: float, hz: float,
                 seconds: float):
    print(f"\nDreieck auf {axis.upper()}: +/-{volts:.2f} V bei {hz:.0f} Hz, "
          f"{seconds:.0f} s")
    if hz <= 30:
        print("  Langsam genug, um den Spiegel zu sehen -- noch nichts zu hoeren.")
    else:
        print("  Hier sollte der Scanner hoerbar singen.")
    print("  Treiber im Blick behalten; bei deutlicher Erwaermung abbrechen.\n")
    fw.send(f"tri {axis} {volts:.3f} {hz:.1f}")
    time.sleep(seconds)
    fw.send("stop")
    print("\nfertig, beide Achsen auf Mitte")


def run_shell(fw: TestFirmware):
    print("\nBefehle direkt eingeben, leere Zeile oder Strg-C beendet.")
    print("  ? | x <code> | y <code> | v <x|y> <volt> | tri <x|y> <volt> <hz> | stop\n")
    fw.send("?")
    while True:
        try:
            line = input("galvo> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            break
        fw.send(line, settle=0.3)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mode", choices=("steps", "tri", "shell"))
    p.add_argument("--port", default="COM7")
    p.add_argument("--axis", default="y", choices=("x", "y"),
                   help="y is the fast axis in the production firmware")
    p.add_argument("--volts", type=float, default=1.0,
                   help="amplitude; the firmware clamps to +/-5 V")
    p.add_argument("--hold", type=float, default=12.0,
                   help="seconds per step in 'steps' mode")
    p.add_argument("--hz", type=float, default=10.0, help="'tri' mode")
    p.add_argument("--seconds", type=float, default=10.0, help="'tri' mode")
    args = p.parse_args(argv)

    try:
        fw = TestFirmware(args.port)
    except serial.SerialException as e:
        sys.exit(f"{args.port} liess sich nicht oeffnen: {e}")

    print(f"{args.port} offen")
    with fw:
        if args.mode == "steps":
            run_steps(fw, args.axis, args.volts, args.hold)
        elif args.mode == "tri":
            run_triangle(fw, args.axis, args.volts, args.hz, args.seconds)
        else:
            run_shell(fw)


if __name__ == "__main__":
    main()
