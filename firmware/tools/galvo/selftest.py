#!/usr/bin/env python3
"""
Bench test for the UC2 galvo scanner board -- is the mirror actually moving?

The board answering JSON only proves the microcontroller is alive. It says
nothing about the MCP4822, the LM324 output stage, the cabling or the mirror.
This walks the chain from the outside in, so a failure lands in one place.

Needs only pyserial, so it runs without napari or ImSwitch:

    python galvo_selftest.py --port COM7               # everything
    python galvo_selftest.py --port COM7 --staircase   # DC steps, for a meter
    python galvo_selftest.py --port COM7 --sweep       # visible sweep only
    python galvo_selftest.py --port COM7 --park 2034   # hold one position (2034 = 0 V)

## What to measure

**Staircase** is the decisive test and needs no optics. The board is put in
SINGLE mode, which holds the mirrors at a fixed DAC code, and stepped through
786 / 1410 / 2034 / 2658 / 3282, i.e. +5 / +2.5 / 0 / -2.5 / -5 V. Put a
multimeter on the X (and then Y) differential output and read it at each
step: the voltage must fall monotonically from about +5 V through 0 V to
about -5 V. Since 2026-12 the DAC runs at gain 2x and the output is bipolar
and inverted (V = 8.147 V - 4.0054 mV * code, measured -- see PINOUT.md), and
the firmware refuses any code outside 786..3282 (+/-5 V).
If it does, DAC, op-amp stage and wiring are all good and anything still
wrong is mechanical or optical.

If the voltage does not move at all, the fault is before the connector --
suspect the SPI wiring to the MCP4822 (SCK GPIO7, SDI GPIO9, CS GPIO8,
LDAC GPIO6 on the UC2 board pinout).

**Sweep** is the visual check: with the illumination on, a slow wide sweep
should draw a visible line rather than a point.
"""
from __future__ import annotations

import argparse
import json
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("pyserial is required:  pip install pyserial")

DAC_MAX = 4095
# Mirror of napari_lsft/_devices/galvo.py and the firmware's galvoSafeCode(). This
# script needs only pyserial, so the constants are repeated here.
DAC_ZERO_CODE = 2034      # 0 V -- rest, the only safe park
DAC_FULL_CODE = 786       # +5 V -- the driver's full rated input
DAC_NEG_FULL_CODE = 3282  # -5 V
DAC_V_AT_CODE_0 = 8.147
DAC_V_PER_CODE = -0.0040054   # gain 2x, confirmed 2026-12-17 (PINOUT.md)


class Board:
    """Minimal client for the galvo firmware's ++/-- framed JSON.

    Three quirks of that firmware are handled here, all of them load-bearing:
    opening the port reboots the board, replies take up to a whole rendered
    frame, and a long command overruns the receive buffer while it is drawing
    and is then dropped without a reply. So: wait after opening, wait long for
    replies, and keep every command short.
    """

    def __init__(self, port: str, baudrate: int = 115200, timeout: float = 12.0,
                 debug: bool = False):
        self.timeout = timeout
        self.debug = debug
        # DTR/RTS held low before opening: the S3 resets when RTS is set while
        # DTR is clear, which pyserial's default open and close pass through.
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate, self.ser.timeout = port, baudrate, 0.3
        self.ser.dtr = False
        self.ser.rts = False
        self.ser.open()
        self.ser.reset_input_buffer()
        self.qid = 0

    def close(self):
        self.ser.close()

    def send(self, payload: dict):
        self.qid += 1
        raw = json.dumps(dict(payload, qid=self.qid)) + "\n"
        if self.debug:
            print("   >", raw.strip())
        self.ser.write(raw.encode())

        deadline = time.time() + self.timeout
        buffer, inside = "", False
        while time.time() < deadline:
            line = self.ser.readline().decode("utf-8", "replace").strip()
            if not line:
                continue
            if self.debug:
                print("   <", line)
            if line == "++":
                inside, buffer = True, ""
            elif line == "--":
                try:
                    return json.loads(buffer)
                except json.JSONDecodeError:
                    return {"unparsed": buffer}
            elif inside:
                buffer += line
            # everything else is ESP_LOG chatter from the render loop
        return None


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))
    return ok


def volts(code: int) -> str:
    """Roughly what the differential output should read at this DAC code."""
    code = max(DAC_FULL_CODE, min(DAC_NEG_FULL_CODE, code))  # +/-5 V window
    return f"{DAC_V_AT_CODE_0 + DAC_V_PER_CODE * code:+6.2f} V"


def staircase(board: Board, axis: str, dwell: float, results: list):
    print(f"\n--- {axis} staircase: put the meter on the {axis} output ---")
    key = "X_POS" if axis == "X" else "Y_POS"
    other = "Y_POS" if axis == "X" else "X_POS"
    span = DAC_NEG_FULL_CODE - DAC_FULL_CODE
    for code in (DAC_FULL_CODE + round(span * f) for f in (0, .25, .5, .75, 1)):
        r = board.send({"task": "/galvo_act", "SINGLE": True,
                        key: code, other: DAC_ZERO_CODE})
        ok = bool(r) and r.get("status") == "success"
        print(f"   {axis} = {code:>4}   expect about {volts(code)}"
              f"   {'ok' if ok else 'NO REPLY'}", flush=True)
        results.append(ok)
        time.sleep(dwell)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="COM7")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--dwell", type=float, default=4.0,
                    help="seconds to hold each staircase step (default 4)")
    ap.add_argument("--staircase", action="store_true", help="DC steps only")
    ap.add_argument("--sweep", action="store_true", help="visible sweep only")
    ap.add_argument("--park", type=int, metavar="CODE",
                    help="hold both mirrors at CODE and exit")
    ap.add_argument("--debug", action="store_true", help="dump raw traffic")
    args = ap.parse_args(argv)

    print(f"Port {args.port} @ {args.baud}  (opening resets the board)")
    board = Board(args.port, args.baud, debug=args.debug)
    results = []

    try:
        state = board.send({"task": "/state_get"}) or {}
        name = state.get("identifier_name")
        results.append(check("board identifies as a galvo scanner",
                             name == "UC2_GalvoScanner",
                             f"{name} {state.get('identifier_id', '')}"))
        if name != "UC2_GalvoScanner":
            print("\nWrong board? The LSFT laser/rotation board reports "
                  "'LSFT-ESP32' and lives on its own port.")
            return 1

        # Same check as napari_lsft: the firmware must use this script's code
        # mapping, or every position below means something else.
        info = board.send({"task": "/galvo_get"}) or {}
        want = (DAC_ZERO_CODE, DAC_FULL_CODE, DAC_NEG_FULL_CODE)
        got = (info.get("DAC_ZERO"), info.get("DAC_POS_5V"), info.get("DAC_NEG_5V"))
        results.append(check("firmware uses the bipolar code mapping",
                             got == want, f"board {got}, script {want}"))
        if got != want:
            print("\nFlash firmware/galvo from this repository first. Sending "
                  "positions to another mapping can drive full deflection.")
            return 1

        if args.park is not None:
            code = max(DAC_FULL_CODE, min(DAC_NEG_FULL_CODE, args.park))
            r = board.send({"task": "/galvo_act", "SINGLE": True,
                            "X_POS": code, "Y_POS": code})
            results.append(check(f"parked at {code}",
                                 bool(r) and r.get("status") == "success",
                                 f"expect about {volts(code)} on both outputs"))
            return 0 if all(results) else 1

        do_all = not (args.staircase or args.sweep)

        if args.staircase or do_all:
            staircase(board, "X", args.dwell, results)
            staircase(board, "Y", args.dwell, results)

        if args.sweep or do_all:
            print("\n--- slow wide sweep on the fast axis (Y) for 10 s ---")
            print("   with the illumination on, the beam should draw a line.")
            # Short commands, slow axis parked first: that collapses the frame
            # so the ones after it are answered quickly.
            for payload in (
                {"task": "/galvo_act", "X_MIN": DAC_ZERO_CODE,
                 "X_MAX": DAC_ZERO_CODE},
                {"task": "/galvo_act", "STEP_X": 1, "STEP_Y": 8},
                # +/-2.5 V about rest: wide enough to see, half the travel.
                {"task": "/galvo_act", "Y_MIN": (DAC_FULL_CODE + DAC_ZERO_CODE) // 2,
                 "Y_MAX": (DAC_ZERO_CODE + DAC_NEG_FULL_CODE) // 2},
                {"task": "/galvo_act", "tPixelDwelltime": 200, "SNAKE": True},
                {"task": "/galvo_act", "SINGLE": False},
            ):
                r = board.send(payload)
                results.append(bool(r) and r.get("status") == "success")
            check("sweep configured and started", all(results[-5:]))
            time.sleep(10)

            back = board.send({"task": "/galvo_get"}) or {}
            results.append(check("still sweeping afterwards",
                                 back.get("SINGLE") is False,
                                 f"Y {back.get('Y_MIN')}..{back.get('Y_MAX')} "
                                 f"step {back.get('STEP_Y')}"))
    finally:
        # Leave the mirrors at rest (0 V) rather than mid-scan.
        try:
            board.send({"task": "/galvo_act", "SINGLE": True,
                        "X_POS": DAC_ZERO_CODE, "Y_POS": DAC_ZERO_CODE})
        except Exception:
            pass
        board.close()

    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    if failed:
        print("A reply timing out is not always a dead board: it only reads "
              "serial between frames. Retry with a longer --dwell first.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
