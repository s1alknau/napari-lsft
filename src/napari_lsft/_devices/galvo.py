"""
Client for the UC2 galvo scanner board (Seeed XIAO ESP32-S3 + MCP4822).

The light sheet is swept by a *second* board on its own USB port, running
``openUC2/openUC2-LaserScanner``. It speaks the same ``++``/``--`` framed JSON
as the LSFT board, but a different galvo dialect: flat ``/galvo_act`` fields
rather than the ``/dac_act`` of :meth:`ESP32Controller.light_sheet_on`. See
``acquisition/galvo_scanner.md``.

Three properties of that firmware shape this client, and all three were found
the hard way:

* **Opening the port used to reboot it.** pyserial asserts DTR/RTS on open
  (and Windows drops them on close); the S3's USB-Serial/JTAG reads the moment
  RTS is set while DTR is clear as a reset. :func:`open_without_reset` now
  opens with both lines held low from the start, so neither opening nor
  closing should reset the board. :meth:`GalvoScanner.connect` still falls
  back to waiting out a boot if the first query goes unanswered.
* **Serial is serviced once per rendered frame.** Replies take up to a whole
  frame, and a long command overruns the USB-CDC receive buffer while the board
  is busy drawing -- it is then silently truncated and never answered. So every
  command here is short, and the configuration is split across several of them
  (``/galvo_act`` merges whatever fields are present).
* **The sheet is sent whole when it starts.** :meth:`light_sheet_on` sends
  one ``/sheet_act`` with axis, centre, width, frequency and shape; the
  firmware computes the waveform from its clock. Nothing of it is stored on
  the board, so a reboot always comes up at rest.

Axis roles are inverted from what the names suggest: the firmware's own comment
reads *"BEWARE: Y is pixelclock"*. **Y is the fast axis** and X indexes lines,
so the sheet is swept on Y with X parked.

The code-to-volts mapping is not what the obvious reading suggests, and
believing the obvious model once parked the mirror at 80% deflection and
cooked the driver. Since 2026-12 the firmware runs the DAC at gain 2x and the
output is **bipolar**: 0 V at code 2034, +5 V at 786, -5 V at 3282, voltage
*falling* as the code rises. Predicted from the gain-1x measurement and the
schematic, and confirmed on the rig 2026-12-17 -- see the constants below and
``firmware/PINOUT.md``. :meth:`GalvoScanner.connect` refuses a firmware that
reports a different mapping.
"""

from __future__ import annotations

import json
import math
import threading
import time
from typing import Any, Dict, Optional

#: Full scale of the on-board 12-bit DAC.
DAC_MAX = 4095

# --------------------------------------------------------------------------
# Transfer function of this board
# --------------------------------------------------------------------------
# The output stage (upstream KICAD/, LM324) is a difference amplifier of about
# 4 between a 2.048 V reference (ADR5040) and the DAC:
#
#     V = 4 * (2.048 V - V_dac)
#
# Measured at the driver's signal input with the DAC at gain 1x (V_dac
# 0..2.048 V, the setting until 2026-12), five codes across the range:
#
#     code 1024 -> 6.11 V      code 2560 -> 3.03 V
#     code 1536 -> 5.08 V      code 3071 -> 2.01 V
#     code 2048 -> 4.00 V
#
# A straight line through them, worst residual 46 mV:
#
#     V = 8.147 V - 2.0027 mV * code          (gain 1x, measured)
#
# At gain 1x the DAC never reaches the reference, so the output was unipolar:
# 0 V at code 4068, nothing below zero, and code 2048 -- the "obvious" middle
# -- at +4 V. Parking there held the mirror hard against its stop.
#
# The firmware now runs the DAC at gain 2x (V_dac 0..4.096 V). The reference
# then sits mid-range and the output is bipolar. Same intercept, twice the
# slope:
#
#     V = 8.147 V - 4.0054 mV * code          (gain 2x, predicted)
#
# Measured 2026-12-17 on DAC A, five codes 1036..3032:
#
#     V = 8.117 V - 3.996 mV * code           (worst residual < 10 mV)
#
# i.e. 0 V at code 2031, +5 V at 780, -5 V at 3282; DAC B read the same. The
# predicted constants are kept: they are within 3 codes of the fit at zero,
# and where they differ (+5 V) they err towards less deflection (786 gives
# +4.98 V). Re-fit with ``galvoctl.py calibrate`` / ``fit`` if the board is
# swapped, and update SPIRenderer.h with them.
DAC_V_AT_CODE_0 = 8.147
DAC_V_PER_CODE = -0.0040054

#: What the driver accepts: the 40K-HT board's analogue input is +/-5 V
#: differential, 200 kOhm (a +/-10 V range is a factory option; this rig has
#: the +/-5 V one). Asking for more does not scan wider -- it demands
#: deflection the mirror does not have and leaves the servo grinding against
#: its end stop.
SCANNER_INPUT_V = 5.0


def volts_to_code(volts: float) -> int:
    """DAC code for a differential output voltage."""
    return int(round((volts - DAC_V_AT_CODE_0) / DAC_V_PER_CODE))


def code_to_volts(code: int) -> float:
    """Differential output voltage for a DAC code."""
    return DAC_V_AT_CODE_0 + DAC_V_PER_CODE * code


#: Code that puts 0 V on the scanner -- the mirror's rest position, and the
#: only place it draws no holding current. Park here.
DAC_ZERO_CODE = volts_to_code(0.0)

#: Code at full positive deflection (+SCANNER_INPUT_V). Lower than
#: DAC_ZERO_CODE, because voltage falls as the code rises.
DAC_FULL_CODE = volts_to_code(SCANNER_INPUT_V)

#: Code at full negative deflection (-SCANNER_INPUT_V).
DAC_NEG_FULL_CODE = volts_to_code(-SCANNER_INPUT_V)

#: Lowest and highest code ever sent: the +/-5 V window.
DAC_CODE_MIN = min(DAC_FULL_CODE, DAC_NEG_FULL_CODE)
DAC_CODE_MAX = max(DAC_FULL_CODE, DAC_NEG_FULL_CODE)

#: The natural centre for a sweep: the rest position, now that the output
#: swings both ways about it.
DAC_CENTER = DAC_ZERO_CODE

#: Widest sweep that stays inside +/-SCANNER_INPUT_V. This is a *limit*, not
#: a default -- see DAC_SAFE_WIDTH.
DAC_MAX_WIDTH = DAC_CODE_MAX - DAC_CODE_MIN

#: What the GUI starts with: 1 V wide, +/-0.5 V about rest -- a tenth of the
#: full +/-5 V span, +/-1 deg mechanical at the factory scaling, a sheet about
#: 1.7 mm long (see sheet_geometry()).
#:
#: Full deflection is the worst case the rig can produce -- maximum coil
#: current, maximum dissipation everywhere in the motor path -- and one
#: careless click on "Light sheet ON" is enough to reach it. A light sheet
#: needs a few degrees, not the mirror's whole travel, so there is no reason
#: for the default to sit anywhere near the limit. Widen it deliberately if a
#: wider sheet is really wanted, and watch the temperature while doing so.
DAC_SAFE_WIDTH = volts_to_code(-0.5) - volts_to_code(0.5)

#: The default sweep is centred on the rest position.
DAC_SAFE_CENTER = DAC_ZERO_CODE


# --------------------------------------------------------------------------
# Scan geometry: volts -> mirror angle -> sheet position in the sample
# --------------------------------------------------------------------------
# Mirror angle per volt. The 40K-HT driver ships scaled to +/-20 deg optical
# at +/-5 V, i.e. +/-10 deg mechanical: 2 deg mechanical per volt. NOMINAL --
# the seller's figure, not measured on this rig; the driver's gain trimmer
# changes it. Measure it (spot travel on a screen at a known distance) and
# replace this number if the sheet length matters.
SCANNER_DEG_MECH_PER_VOLT = 2.0

#: Sheet travel in the sample per degree of *mechanical* mirror rotation,
#: from the Stand 6 raytrace (LSFT_inventor/optik/ERGEBNIS.md): AC127-025-A
#: focus lens, 25 mm * tan(2 deg). X (DAC A, galvo 1, lower mirror) moves the
#: sheet in Y, Y (DAC B, galvo 2, upper mirror) moves it in Z.
SHEET_MM_PER_DEG_MECH = {"X": 0.87, "Y": 0.86}

#: Mechanical half-angle up to which the beam clears the focus lens without
#: loss (same raytrace): galvo 1 to +/-3 deg (81 % at 4, 50 % at 5), galvo 2 to
#: +/-4 deg. Beyond it the sheet edge is clipped, not the scanner harmed.
OPTICS_CLEAR_DEG_MECH = {"X": 3.0, "Y": 4.0}


def mm_per_volt(axis: str) -> float:
    """Sheet travel in the sample per volt on ``axis`` (nominal)."""
    axis = "X" if str(axis).upper().startswith("X") else "Y"
    return SCANNER_DEG_MECH_PER_VOLT * SHEET_MM_PER_DEG_MECH[axis]


def mm_to_code(mm: float, axis: str) -> int:
    """DAC code that puts the sheet ``mm`` from rest (nominal scaling)."""
    return volts_to_code(mm / mm_per_volt(axis))


def code_to_mm(code: int, axis: str) -> float:
    """Sheet offset from rest for a DAC code (nominal scaling)."""
    return code_to_volts(code) * mm_per_volt(axis)


def length_to_width(length_mm: float, axis: str) -> int:
    """Sweep width in DAC codes for a sheet ``length_mm`` long."""
    return int(round(abs(length_mm) / mm_per_volt(axis) / abs(DAC_V_PER_CODE)))


def sheet_geometry(center: int, width: int, axis: str = "Y") -> Dict[str, float]:
    """What a sweep means at the mirror and in the sample.

    Returns the half-amplitude in volts and in degrees (mechanical and
    optical), the sheet's full length and the centre's offset from rest in
    mm, and whether the edges stay inside the optics' loss-free range. Based
    on SCANNER_DEG_MECH_PER_VOLT (nominal) and the raytrace -- a readout, not
    a measurement.
    """
    axis = "X" if str(axis).upper().startswith("X") else "Y"
    half_v = abs(DAC_V_PER_CODE) * int(width) / 2
    centre_v = code_to_volts(int(center))
    half_deg = half_v * SCANNER_DEG_MECH_PER_VOLT
    centre_deg = centre_v * SCANNER_DEG_MECH_PER_VOLT
    mm_per_deg = SHEET_MM_PER_DEG_MECH[axis]
    edge_deg = abs(centre_deg) + half_deg
    return {
        "half_volts": half_v,
        "half_deg_mech": half_deg,
        "half_deg_opt": 2 * half_deg,
        "length_mm": 2 * half_deg * mm_per_deg,
        "centre_mm": centre_deg * mm_per_deg,
        "edge_deg_mech": edge_deg,
        "clear": edge_deg <= OPTICS_CLEAR_DEG_MECH[axis],
    }


# --------------------------------------------------------------------------
# Speed limits
# --------------------------------------------------------------------------
# The voltage window above keeps every code legal; it says nothing about how
# fast the codes change. A full-width sweep with a big step and no dwell is a
# near-square wave at full deflection in the kHz range -- every value inside
# 0..5 V, the coil and driver overheating. So the sweep is held to:
#
# * at most GALVO_MAX_JUMP_CODES per point (~0.13 V), and
# * at most GALVO_MAX_SLEW_CODES_PER_MS (~1 V/ms): 0..5 V takes at least
#   5 ms, so a full +/-5 V sweep tops out at a ~50 Hz triangle and a 1 V
#   sweep at ~500 Hz.
#
# The firmware enforces the same two numbers on every DAC word (SPIRenderer.h);
# the plugin applies them too, so its settings say what really happens and an
# older firmware is protected as well. Both are in codes, so they halved when
# the DAC went to gain 2x (4 mV a code). Conservative for a 40 Kpps scanner
# (small-step response <= 0.5 ms; the datasheet gives no large-signal
# bandwidth): raise both together, here and in the firmware, only against a
# temperature run -- drivers 1 A mean, galvos 45 degC.
GALVO_MAX_JUMP_CODES = 32
GALVO_MAX_SLEW_CODES_PER_MS = 250


#: Sheet waveform shapes, as the fraction of each period spent turning round
#: (the firmware's ROUND): 0 is a triangle -- constant speed, so even
#: illumination, but sharp reversals; 1 is a sine -- gentlest on the scanner,
#: but the beam lingers at the ends, so they come out brighter; in between,
#: a triangle with rounded reversals, even over its straight part.
SHEET_SHAPES = {"triangle": 0.0, "rounded": 0.3, "sine": 1.0}


def sheet_peak_slope(rounding: float) -> float:
    """Peak speed of the sheet waveform, in half-widths per period
    (4 for a triangle, 2*pi for a sine). Mirror of the firmware's
    sheetPeakSlope()."""
    r = min(1.0, max(0.0, float(rounding)))
    return 2.0 / (0.5 - 0.5 * r * (1.0 - 2.0 / math.pi))


def sheet_max_hz(width: int, rounding: float) -> float:
    """Highest sweep frequency the slew limit allows for this width and
    shape. The firmware lowers any faster request to this."""
    if int(width) <= 0:
        return 0.0
    return (GALVO_MAX_SLEW_CODES_PER_MS * 1000.0
            / (sheet_peak_slope(rounding) * int(width) / 2))


def whole_sweeps(exposure_s: float, hz: float, max_s: float = 1.0) -> float:
    """Exposure nearest to ``exposure_s`` that covers a whole number of sweeps
    (there and back), at least one and at most ``max_s``.

    A rolling shutter starts each row at another moment of the sweep; only
    over whole sweeps does every row still collect the same light.
    """
    n = min(max(1, round(exposure_s * hz)), math.floor(max_s * hz + 1e-9))
    if n < 1:
        raise ValueError(f"One sweep at {hz:g} Hz is longer than {max_s:g} s.")
    return n / hz


def sheet_uniform_fraction(rounding: float) -> float:
    """Fraction of the sheet's length swept at constant speed -- i.e. evenly
    lit. 1 for a triangle, 0 for a sine."""
    r = min(1.0, max(0.0, float(rounding)))
    return sheet_peak_slope(r) * (0.5 - 0.5 * r) / 2


# --------------------------------------------------------------------------
# Scan geometry: volts -> mirror angle -> sheet position in the sample
# --------------------------------------------------------------------------
# Mirror angle per volt. The 40K-HT driver ships scaled to +/-20 deg optical
# at +/-5 V, i.e. +/-10 deg mechanical: 2 deg mechanical per volt. NOMINAL --
# the seller's figure, not measured on this rig; the driver's gain trimmer
# changes it. Measure it (spot travel on a screen at a known distance) and
# replace this number if the sheet length matters.
SCANNER_DEG_MECH_PER_VOLT = 2.0

#: Sheet travel in the sample per degree of *mechanical* mirror rotation,
#: from the Stand 6 raytrace (LSFT_inventor/optik/ERGEBNIS.md): AC127-025-A
#: focus lens, 25 mm * tan(2 deg). X (DAC A, galvo 1, lower mirror) moves the
#: sheet in Y, Y (DAC B, galvo 2, upper mirror) moves it in Z.
SHEET_MM_PER_DEG_MECH = {"X": 0.87, "Y": 0.86}

#: Mechanical half-angle up to which the beam clears the focus lens without
#: loss (same raytrace): galvo 1 to +/-3 deg (81 % at 4, 50 % at 5), galvo 2 to
#: +/-4 deg. Beyond it the sheet edge is clipped, not the scanner harmed.
OPTICS_CLEAR_DEG_MECH = {"X": 3.0, "Y": 4.0}


def mm_per_volt(axis: str) -> float:
    """Sheet travel in the sample per volt on ``axis`` (nominal)."""
    axis = "X" if str(axis).upper().startswith("X") else "Y"
    return SCANNER_DEG_MECH_PER_VOLT * SHEET_MM_PER_DEG_MECH[axis]


def mm_to_code(mm: float, axis: str) -> int:
    """DAC code that puts the sheet ``mm`` from rest (nominal scaling)."""
    return volts_to_code(mm / mm_per_volt(axis))


def code_to_mm(code: int, axis: str) -> float:
    """Sheet offset from rest for a DAC code (nominal scaling)."""
    return code_to_volts(code) * mm_per_volt(axis)


def length_to_width(length_mm: float, axis: str) -> int:
    """Sweep width in DAC codes for a sheet ``length_mm`` long."""
    return int(round(abs(length_mm) / mm_per_volt(axis) / abs(DAC_V_PER_CODE)))


def sheet_geometry(center: int, width: int, axis: str = "Y") -> Dict[str, float]:
    """What a sweep means at the mirror and in the sample.

    Returns the half-amplitude in volts and in degrees (mechanical and
    optical), the sheet's full length and the centre's offset from rest in
    mm, and whether the edges stay inside the optics' loss-free range. Based
    on SCANNER_DEG_MECH_PER_VOLT (nominal) and the raytrace -- a readout, not
    a measurement.
    """
    axis = "X" if str(axis).upper().startswith("X") else "Y"
    half_v = abs(DAC_V_PER_CODE) * int(width) / 2
    centre_v = code_to_volts(int(center))
    half_deg = half_v * SCANNER_DEG_MECH_PER_VOLT
    centre_deg = centre_v * SCANNER_DEG_MECH_PER_VOLT
    mm_per_deg = SHEET_MM_PER_DEG_MECH[axis]
    edge_deg = abs(centre_deg) + half_deg
    return {
        "half_volts": half_v,
        "half_deg_mech": half_deg,
        "half_deg_opt": 2 * half_deg,
        "length_mm": 2 * half_deg * mm_per_deg,
        "centre_mm": centre_deg * mm_per_deg,
        "edge_deg_mech": edge_deg,
        "clear": edge_deg <= OPTICS_CLEAR_DEG_MECH[axis],
    }


# --------------------------------------------------------------------------
# Speed limits
# --------------------------------------------------------------------------
# The voltage window above keeps every code legal; it says nothing about how
# fast the codes change. A full-width sweep with a big step and no dwell is a
# near-square wave at full deflection in the kHz range -- every value inside
# 0..5 V, the coil and driver overheating. So the sweep is held to:
#
# * at most GALVO_MAX_JUMP_CODES per point (~0.13 V), and
# * at most GALVO_MAX_SLEW_CODES_PER_MS (~1 V/ms): 0..5 V takes at least
#   5 ms, so a full +/-5 V sweep tops out at a ~50 Hz triangle and a 1 V
#   sweep at ~500 Hz.
#
# The firmware enforces the same two numbers on every DAC word (SPIRenderer.h);
# the plugin applies them too, so its settings say what really happens and an
# older firmware is protected as well. Both are in codes, so they halved when
# the DAC went to gain 2x (4 mV a code). Conservative for a 40 Kpps scanner
# (small-step response <= 0.5 ms; the datasheet gives no large-signal
# bandwidth): raise both together, here and in the firmware, only against a
# temperature run -- drivers 1 A mean, galvos 45 degC.
GALVO_MAX_JUMP_CODES = 32
GALVO_MAX_SLEW_CODES_PER_MS = 250


def min_dwell_us(step: int) -> int:
    """Shortest dwell per point that keeps a sweep of ``step`` codes within
    the slew limit."""
    step = max(1, int(step))
    return -(-step * 1000 // GALVO_MAX_SLEW_CODES_PER_MS)  # ceil


def sweep_hz(width: int, step: int, dwell_us: int) -> float:
    """Upper bound on the triangle frequency of a snake sweep.

    Counts only the dwell (or the slew minimum). The firmware's own cost per
    point -- about half a millisecond, PINOUT.md "Scanning: the point count
    sets the rate" -- comes on top, so the real sweep is slower.
    """
    points = max(1, int(width) // max(1, int(step)))
    period_us = 2 * points * max(int(dwell_us), min_dwell_us(step), 1)
    return 1e6 / period_us


def open_without_reset(port: str, baudrate: int = 115200, timeout: float = 0.3):
    """Open ``port`` with DTR and RTS held low, so the ESP32-S3 does not reset.

    The S3's USB-Serial/JTAG resets the chip when RTS is asserted while DTR is
    clear. pyserial's default open asserts both, one after the other, and
    closing drops them again -- each passes through that state. Fixing both
    lines low *before* the port opens means they never change, on open or on
    close. Flashing still needs the reset; esptool does its own.
    """
    import serial  # lazy: optional dependency

    ser = serial.Serial()
    ser.port, ser.baudrate, ser.timeout = port, baudrate, timeout
    ser.dtr = False
    ser.rts = False
    ser.open()
    return ser


class GalvoNotAvailable(RuntimeError):
    """Raised when pyserial is missing or the board could not be reached."""


class GalvoScanner:
    """Light-sheet sweep on the UC2 galvo scanner board.

    Parameters
    ----------
    port : str
        Serial port of the galvo board (e.g. ``"COM7"``). Unlike the LSFT
        board this one has no auto-detection: it enumerates as a bare
        ``USB-Serial/JTAG`` device with no distinguishing description.
    baudrate : int
        Nominal only -- the S3's USB-Serial/JTAG rate is virtual.
    timeout : float
        Seconds to wait for a reply. Generous by default because the firmware
        only reads serial between frames.
    boot_delay : float
        Seconds to wait if the board does not answer at once -- it has just
        been plugged in or powered, or the port was opened elsewhere with the
        reset lines toggled. Not spent on a normal connect any more.
    """

    def __init__(
        self,
        port: str = "COM7",
        baudrate: int = 115200,
        timeout: float = 12.0,
        boot_delay: float = 2.5,
        max_volts: float = SCANNER_INPUT_V,
    ):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.boot_delay = boot_delay
        # Codes outside this window are never sent, whatever is asked for.
        # The window runs from +max_volts to -max_volts. The codes are
        # inverted -- more volts is a lower code -- so the bounds have to be
        # sorted, not assumed.
        self.max_volts = max_volts
        bounds = (volts_to_code(abs(max_volts)), volts_to_code(-abs(max_volts)))
        self._code_lo, self._code_hi = min(bounds), max(bounds)
        self._serial = None
        self._lock = threading.RLock()  # the scan and the panel both send
        #: The firmware can trigger a camera (:meth:`trigger_frame`).
        self.can_trigger = False
        self._qid = 0
        self._sheet: Dict[str, Any] = dict(
            center=DAC_SAFE_CENTER, width=DAC_SAFE_WIDTH, hz=100.0,
            rounding=SHEET_SHAPES["rounded"], park=DAC_ZERO_CODE, axis="Y",
        )
        #: Frequency the firmware actually runs, from its last reply.
        self.sheet_hz: Optional[float] = None

    # ------------------------------------------------------------------ #
    # Connection
    # ------------------------------------------------------------------ #
    def connect(self, configure: bool = True):
        """Open the port without resetting the board, check it, park the mirrors.

        The port is opened with DTR/RTS held low (:func:`open_without_reset`),
        so the board keeps running and the first query is answered at once. If
        it is not -- the board is still booting -- wait ``boot_delay`` once and
        ask again. Then the firmware's DAC mapping is checked, and with
        ``configure`` (the default) both mirrors are parked at rest. Nothing
        sweeps until :meth:`light_sheet_on`.
        """
        try:
            import serial  # noqa: F401  lazy: optional dependency
        except ImportError as e:
            raise GalvoNotAvailable(
                "pyserial is not installed. Run `pip install pyserial` in the "
                "environment that runs napari."
            ) from e
        try:
            self._serial = open_without_reset(self.port, self.baudrate, timeout=0.3)
        except Exception as e:  # pragma: no cover - hardware dependent
            raise GalvoNotAvailable(f"Could not open {self.port}: {e}") from e

        self._serial.reset_input_buffer()
        state = self.command({"task": "/state_get"}, wait=1.5)
        if not state:
            time.sleep(self.boot_delay)
            self._serial.reset_input_buffer()
            state = self.command({"task": "/state_get"})
        state = state or {}
        name = state.get("identifier_name")
        if name != "UC2_GalvoScanner":
            self.close()
            raise GalvoNotAvailable(
                f"{self.port} did not identify as a UC2 galvo scanner "
                f"(got {name!r}). Is this the LSFT board?"
            )
        self._identity = f"{name} {state.get('identifier_id', '')}".strip()

        # The firmware must use the same code mapping as this client before
        # any position is sent: a gain-1x firmware reads 2034 as +4 V, and a
        # gain-2x firmware would read the old 0 V code 4068 as -8 V.
        self._check_mapping()

        if configure:
            # Connecting means "mirrors at rest". Sending the sweep settings
            # here would start the sweep: the firmware switches to scanning
            # whenever scan parameters arrive. light_sheet_on() sends them.
            self.park()
        return self

    def _check_mapping(self):
        """Refuse a firmware whose DAC mapping differs from this client's."""
        info = self.command({"task": "/galvo_get"}) or {}
        want = {"DAC_ZERO": DAC_ZERO_CODE, "DAC_POS_5V": DAC_FULL_CODE,
                "DAC_NEG_5V": DAC_NEG_FULL_CODE}
        got = {k: info.get(k) for k in want}
        self.can_trigger = bool(info.get("TRIG_ACT"))
        if got != want:
            self.close()
            raise GalvoNotAvailable(
                f"Galvo firmware on {self.port} reports DAC mapping {got}, "
                f"this client expects {want}. Flash the firmware from this "
                f"repository (firmware/galvo) -- sending positions now could "
                f"drive the scanners to full deflection.")

    def close(self):
        if self._serial is not None:
            try:
                self._serial.close()
            finally:
                self._serial = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()

    @property
    def is_connected(self) -> bool:
        return self._serial is not None and self._serial.is_open

    def identify(self) -> str:
        if not self.is_connected:
            return "not connected"
        return f"{self.port} - {getattr(self, '_identity', 'unknown board')}"

    # ------------------------------------------------------------------ #
    # Protocol
    # ------------------------------------------------------------------ #
    def command(self, payload: Dict[str, Any],
                wait: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Send one short command and return the JSON between ``++``/``--``.

        Returns ``None`` on timeout. Keep payloads short: see the module
        docstring on why a long one is dropped without a reply.
        """
        with self._lock:
            return self._command(payload, wait)

    def _command(self, payload, wait):
        if self._serial is None:
            raise GalvoNotAvailable("Not connected - call connect() first.")

        self._qid += 1
        message = json.dumps(dict(payload, qid=self._qid)) + "\n"
        self._serial.write(message.encode())

        deadline = time.time() + (self.timeout if wait is None else wait)
        buffer, inside = "", False
        while time.time() < deadline:
            line = self._serial.readline().decode("utf-8", "replace").strip()
            if not line:
                continue
            if line == "++":
                inside, buffer = True, ""
            elif line == "--":
                try:
                    return json.loads(buffer)
                except json.JSONDecodeError:
                    return {"unparsed": buffer}
            elif inside:
                buffer += line
            # Anything else is ESP_LOG chatter from the render loop
            # ("I (38631) SPIRenderer: Drawing frame 4 / 10"); it sits outside
            # the markers, so ignoring it here is enough.
        return None

    def _clamp(self, code) -> int:
        """Keep a DAC code inside what the scanner's input can take."""
        return max(self._code_lo, min(self._code_hi, int(code)))

    def status(self) -> Dict[str, Any]:
        """Current parameters as the board reports them (``/galvo_get``)."""
        return self.command({"task": "/galvo_get"}) or {}

    # ------------------------------------------------------------------ #
    # Light sheet
    # ------------------------------------------------------------------ #
    def set_sheet(self, **sheet) -> None:
        """Store the sweep: ``center``, ``width`` (DAC codes), ``hz``,
        ``rounding`` (0 triangle .. 1 sine, see :data:`SHEET_SHAPES`),
        ``park`` (code for the other axis) and ``axis`` (``"X"`` = DAC A,
        ``"Y"`` = DAC B). Nothing is sent; :meth:`light_sheet_on` sends it."""
        unknown = set(sheet) - set(self._sheet)
        if unknown:
            raise TypeError(f"unknown sheet settings: {sorted(unknown)}")
        self._sheet.update(sheet)

    def light_sheet_on(self, **_ignored) -> bool:
        """Start (or change) the sweep stored by :meth:`set_sheet`.

        One ``/sheet_act`` command; the firmware computes the waveform from
        its clock. The sweep is clamped to the +/-5 V window here, and the
        frequency to :func:`sheet_max_hz` -- the firmware does both again.
        The frequency actually run is left in :attr:`sheet_hz`.

        Accepts and ignores the ``frequency`` / ``amplitude`` keywords of
        :meth:`ESP32Controller.light_sheet_on`, so this object can stand in for
        the controller during acquisition.
        """
        s = self._sheet
        axis = "X" if str(s["axis"]).upper().startswith("X") else "Y"
        half = max(0, int(s["width"]) // 2)
        centre = self._clamp(int(s["center"]))
        # Keep the whole sweep inside the window: shrink it if it would spill.
        half = min(half, centre - self._code_lo, self._code_hi - centre)
        width = 2 * half
        rounding = min(1.0, max(0.0, float(s["rounding"])))
        hz = max(0.0, min(float(s["hz"]), sheet_max_hz(width, rounding)))
        reply = self.command({
            "task": "/sheet_act", "AXIS": axis, "CENTRE": centre,
            "WIDTH": width, "HZ": round(hz, 2), "ROUND": round(rounding, 3),
            "OTHER": self._clamp(int(s["park"])),
        })
        ok = bool(reply) and reply.get("status") == "success"
        self.sheet_hz = reply.get("HZ") if ok else None
        return ok

    def light_sheet_off(self) -> bool:
        """Stop sweeping and park both mirrors at rest (0 V)."""
        return self.park()

    def trigger_frame(self, pulse_us: int = 100) -> None:
        """One pulse on the FRAME output at the start of the next sweep.

        Returns as soon as the board has accepted it; the pulse follows
        within one sweep. Raises if the sheet is not sweeping or the firmware
        does not know the command.
        """
        if not self.can_trigger:
            raise GalvoNotAvailable(
                "The galvo firmware cannot trigger a camera yet. Flash the "
                "current one (firmware/galvo).")
        reply = self.command({"task": "/trig_act", "PULSE": int(pulse_us)}, wait=2.0)
        if not reply or reply.get("status") != "success":
            why = (reply or {}).get("info", "no answer")
            raise GalvoNotAvailable(f"Galvo board did not trigger: {why}.")

    def park(self, x: Optional[int] = None, y: Optional[int] = None) -> bool:
        """Hold the mirrors at a fixed position (SINGLE mode).

        Defaults to :data:`DAC_ZERO_CODE` on both axes -- 0 V, the mirror's
        rest position and the only place it draws no holding current. This is
        also :meth:`light_sheet_off`, so an idle rig stays cold.
        """
        x = DAC_ZERO_CODE if x is None else x
        y = DAC_ZERO_CODE if y is None else y
        reply = self.command({
            "task": "/galvo_act", "SINGLE": True,
            "X_POS": self._clamp(x),
            "Y_POS": self._clamp(y),
        })
        return bool(reply) and reply.get("status") == "success"
