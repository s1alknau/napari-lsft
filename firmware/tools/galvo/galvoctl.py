#!/usr/bin/env python3
"""Bench tools for the UC2 galvo board and the driver behind it.

Each subcommand exists because some other way of asking the same question gave
a misleading answer. Those reasons are written down here and in README.md,
because that is the part worth keeping: the measurements are easy, reading
them correctly was not.

    python galvoctl.py status
    python galvoctl.py hold 0v              # park at 0 V and stay there
    python galvoctl.py steps                # staircase, paced for a meter
    python galvoctl.py toggle --volts 0.5   # audible, tangible
    python galvoctl.py sweep --volts 0.5 --hz 200 --shape rounded
    python galvoctl.py calibrate            # measure the code->volts line
    python galvoctl.py fit 1024:6.11 2048:4.00 3071:2.01

Needs pyserial and napari_lsft importable: run from a checkout, or install the
plugin with pip install -e .
"""
from __future__ import annotations

import argparse
import sys
import time

try:
    from napari_lsft._devices.galvo import (DAC_FULL_CODE, DAC_MAX, DAC_NEG_FULL_CODE,
                                    DAC_ZERO_CODE, SHEET_SHAPES,
                                    GalvoNotAvailable, GalvoScanner,
                                    code_to_volts, volts_to_code)
except ImportError:  # pragma: no cover - checkout layout hint
    sys.exit("napari_lsft not importable. Run from the repo, or pip install -e .")


# --------------------------------------------------------------------------
# Connecting
# --------------------------------------------------------------------------
def open_board(args) -> GalvoScanner:
    """Open the port. ``--unclamp`` lifts the client's own +/-5 V limit.

    That limit comes from the measured transfer function, so it has to be
    switchable: while *measuring* that function, leaving it on silently caps
    every code outside the window and you end up calibrating your own clamp.
    """
    max_volts = 10.0 if args.unclamp else 5.0
    try:
        g = GalvoScanner(port=args.port, max_volts=max_volts).connect(configure=False)
    except GalvoNotAvailable as e:
        sys.exit(str(e))
    print(g.identify())
    return g


def resolve(value: str) -> int:
    """Accept a raw DAC code, or a voltage written as ``1.5v``."""
    text = value.strip().lower()
    if text.endswith("v"):
        return volts_to_code(float(text[:-1]))
    return int(float(text))


def park_axis(g: GalvoScanner, axis: str, code: int) -> bool:
    """Drive one axis and hold the other at 0 V -- this rig has one scanner."""
    kw = {"y": code, "x": DAC_ZERO_CODE} if axis == "Y" else \
         {"x": code, "y": DAC_ZERO_CODE}
    return g.park(**kw)


def describe(code: int) -> str:
    return f"code {code:4d}  ({code_to_volts(code):+.2f} V)"


# --------------------------------------------------------------------------
# Subcommands
# --------------------------------------------------------------------------
def cmd_status(g, args):
    state = g.status()
    for key in sorted(state):
        print(f"   {key:18} {state[key]}")
    print(f"\n   +5 V at code {DAC_FULL_CODE}, 0 V at code {DAC_ZERO_CODE}, "
          f"-5 V at code {DAC_NEG_FULL_CODE}")


def cmd_hold(g, args):
    """Hold one position, blocking.

    It used to have to block, because opening and closing the port reset the
    S3. The port is now opened with DTR/RTS held low and the board keeps what
    was set -- but the 24 V-off rule in PINOUT.md stands until that has been
    measured, so this still holds and reports rather than setting and leaving.
    """
    code = resolve(args.position)
    ok = park_axis(g, args.axis, code)
    print(f"\n{args.axis} -> {describe(code)}"
          f"{'' if ok else '   NO ACKNOWLEDGEMENT'}")
    print(f"board reports {args.axis}_POS = {g.status().get(f'{args.axis}_POS')}")
    print(f"\nholding for {args.seconds:.0f} s, Ctrl-C to stop early")
    try:
        time.sleep(args.seconds)
    except KeyboardInterrupt:
        pass


def cmd_steps(g, args):
    """Staircase with long dwells, for reading with a multimeter.

    Measure across the driver's signal input, ``+`` against ``-``, never
    against ground: the output is differential and one leg tells you half the
    story. On this rig the two legs sit symmetrically about ground, so a
    single-ended reading looks like half the real swing.
    """
    seq = (0.0, +args.volts, 0.0, -args.volts, 0.0)
    print(f"\n{len(seq)} steps of {args.hold:.0f} s on {args.axis}\n")
    for i, volts in enumerate(seq, 1):
        code = volts_to_code(volts)
        park_axis(g, args.axis, code)
        print(f"  [{i}/{len(seq)}]  {describe(code)}  -- {args.hold:.0f} s --",
              flush=True)
        time.sleep(args.hold)


def cmd_toggle(g, args):
    """Square steps between 0 V and --volts.

    The one test that can be heard and felt. Sound comes from acceleration,
    so a stepped command is audible where a smooth ramp of the same size is
    silent -- which is why a slow sweep can look like a dead galvo. Put a
    fingertip on the housing.
    """
    hi = volts_to_code(args.volts)
    print(f"\n{describe(DAC_ZERO_CODE)} <-> {describe(hi)} on {args.axis}, "
          f"{args.cycles} cycles of {args.hold:.1f} s")
    print("finger on the housing -- every edge is a kick\n")
    for _ in range(args.cycles):
        for code in (hi, DAC_ZERO_CODE):
            park_axis(g, args.axis, code)
            print(f"   {describe(code)}", flush=True)
            time.sleep(args.hold)


def cmd_sweep(g, args):
    """Continuous light-sheet sweep, +/- --volts about rest, at --hz.

    Below about 10 Hz this is nearly silent and wants watching rather than
    listening. Above 100 Hz it hums. A steady tone whose pitch ignores --hz
    is not the scan at all -- that is the servo oscillating. --shape is
    triangle, rounded or sine; the firmware lowers --hz to what the speed
    limit allows for that amplitude and shape, and says so.
    """
    width = volts_to_code(-args.volts) - volts_to_code(args.volts)
    g.set_sheet(center=DAC_ZERO_CODE, width=width, hz=args.hz,
                rounding=SHEET_SHAPES[args.shape], park=DAC_ZERO_CODE,
                axis=args.axis)
    ok = g.light_sheet_on()
    print(f"\n+/-{args.volts:.2f} V about rest on {args.axis}, {args.shape}, "
          f"asked {args.hz:.0f} Hz -> runs at {g.sheet_hz} Hz"
          f"{'' if ok else '   NOT ACKNOWLEDGED'}\n")
    try:
        for left in range(int(args.seconds), 0, -5):
            print(f"   running, {left:3d} s left", flush=True)
            time.sleep(min(5, left))
    except KeyboardInterrupt:
        pass


def cmd_calibrate(g, args):
    """Walk five codes so the real code->volts line can be measured.

    Do not assume any model -- measure. Voltage *falls* as the code rises.
    At DAC gain 1x the output was unipolar with 0 V at code 4068, and
    believing code 2048 was mid-scale parked the mirror at 80 % of full
    deflection and cooked the driver over several weeks. The gain-2x
    (bipolar) line in _devices/galvo.py is predicted from that, and this is how it
    gets confirmed.

    Read the differential voltage at the driver's signal input at each step,
    then feed the pairs to ``fit``.
    """
    # Inside the firmware's +/-5 V window (DAC_FULL_CODE..DAC_NEG_FULL_CODE):
    # the firmware refuses anything outside it. A swapped board with a
    # different line needs the firmware constants (GALVO_CODE_* in
    # SPIRenderer.h) updated before this can measure it.
    span = DAC_NEG_FULL_CODE - DAC_FULL_CODE
    codes = [DAC_FULL_CODE + round(span * f) for f in (0.1, 0.3, 0.5, 0.7, 0.9)]
    print(f"\n{len(codes)} codes of {args.hold:.0f} s on {args.axis}")
    print("measure '-' against '+' at the driver's signal input\n")
    for i, code in enumerate(codes, 1):
        park_axis(g, args.axis, code)
        got = g.status().get(f"{args.axis}_POS")
        flag = "" if got == code else f"   BOARD REPORTS {got}, NOT {code}"
        print(f"  [{i}/{len(codes)}]  code {code:4d}  -- {args.hold:.0f} s --"
              f"{flag}", flush=True)
        time.sleep(args.hold)
    print("\nnow:  galvoctl.py fit " + " ".join(f"{c}:<volts>" for c in codes))


def cmd_fit(args):
    """Least-squares fit of measured code:volts pairs into the constants."""
    pairs = []
    for item in args.pairs:
        code, volts = item.split(":")
        pairs.append((float(code), float(volts)))
    if len(pairs) < 2:
        sys.exit("need at least two pairs, e.g.  1024:6.11 3071:2.01")

    n = len(pairs)
    mx = sum(c for c, _ in pairs) / n
    my = sum(v for _, v in pairs) / n
    slope = (sum((c - mx) * (v - my) for c, v in pairs)
             / sum((c - mx) ** 2 for c, _ in pairs))
    intercept = my - slope * mx
    resid = max(abs(v - (slope * c + intercept)) for c, v in pairs)

    print(f"\n  V = {intercept:+.3f} V {slope * 1000:+.4f} mV * code")
    print(f"  worst residual {resid:.3f} V"
          f"{'   <- not a straight line, re-measure' if resid > 0.25 else ''}")
    print(f"\n  0 V  at code {-intercept / slope:.0f}")
    print(f"  +5 V at code {(5 - intercept) / slope:.0f}")
    print(f"  -5 V at code {(-5 - intercept) / slope:.0f}")
    print("\nfor firmware/galvo/src/SPIRenderer.h: GALVO_CODE_ZERO_V, "
          "GALVO_CODE_POS_5V, GALVO_CODE_NEG_5V = the three codes above")
    print("\nfor napari_lsft/_devices/galvo.py:")
    print(f"  DAC_V_AT_CODE_0 = {intercept:.3f}")
    print(f"  DAC_V_PER_CODE  = {slope:.7f}")


# --------------------------------------------------------------------------
def main(argv=None):
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", default="COM7")
    p.add_argument("--axis", default="Y", choices=("X", "Y", "x", "y"),
                   help="which DAC output; only one is wired on this rig")
    p.add_argument("--unclamp", action="store_true",
                   help="lift the +/-5 V software limit (calibration only)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="print what the board reports")

    q = sub.add_parser("hold", help="hold one position")
    q.add_argument("position", help="DAC code, or a voltage like 1.5v")
    q.add_argument("--seconds", type=float, default=900.0)

    q = sub.add_parser("steps", help="staircase, paced for a multimeter")
    q.add_argument("--volts", type=float, default=1.0)
    q.add_argument("--hold", type=float, default=12.0)

    q = sub.add_parser("toggle", help="square steps, audible and tangible")
    q.add_argument("--volts", type=float, default=0.5)
    q.add_argument("--cycles", type=int, default=4)
    q.add_argument("--hold", type=float, default=2.0)

    q = sub.add_parser("sweep", help="continuous sweep")
    q.add_argument("--volts", type=float, default=0.5,
                   help="half-amplitude, volts about rest (default 0.5)")
    q.add_argument("--hz", type=float, default=200.0)
    q.add_argument("--shape", choices=("triangle", "rounded", "sine"),
                   default="rounded")
    q.add_argument("--seconds", type=float, default=15.0)

    q = sub.add_parser("calibrate", help="walk codes to measure the line")
    q.add_argument("--hold", type=float, default=14.0)

    q = sub.add_parser("fit", help="turn measured pairs into constants")
    q.add_argument("pairs", nargs="+", metavar="CODE:VOLTS")

    args = p.parse_args(argv)
    args.axis = args.axis.upper()

    if args.cmd == "fit":
        return cmd_fit(args)
    if args.cmd == "calibrate":
        args.unclamp = True  # the clamp is the thing being measured

    g = open_board(args)
    try:
        {"status": cmd_status, "hold": cmd_hold, "steps": cmd_steps,
         "toggle": cmd_toggle, "sweep": cmd_sweep,
         "calibrate": cmd_calibrate}[args.cmd](g, args)
    finally:
        g.park()
        g.close()
        print("\nparked at 0 V, port closed")


if __name__ == "__main__":
    main()
