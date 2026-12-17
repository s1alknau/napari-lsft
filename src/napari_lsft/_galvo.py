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
* **Nothing persists.** The firmware calls ``Preferences`` without ever
  initialising NVS, so settings are lost on reboot -- which, given the point
  above, means on every connect. :meth:`configure_sheet` is therefore called
  from :meth:`connect`.

Axis roles are inverted from what the names suggest: the firmware's own comment
reads *"BEWARE: Y is pixelclock"*. **Y is the fast axis** and X indexes lines,
so the sheet is swept on Y with X parked.

The code-to-volts mapping was measured on this board, not assumed, and it is
not what the obvious reading of the schematic suggests: the output is
**unipolar**, 0 V sits at code 4068 rather than 2048, and voltage *falls* as
the code rises. See the constants below. Believing the obvious model parked the
mirror at 80% deflection and cooked the driver.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Optional

#: Full scale of the on-board 12-bit DAC.
DAC_MAX = 4095

# --------------------------------------------------------------------------
# Measured transfer function of this board
# --------------------------------------------------------------------------
# The obvious model -- code 2048 is mid-scale, the output spans +/-10 V -- is
# wrong for this board, and believing it cost weeks. Measured at the driver's
# signal input, five codes across the range:
#
#     code 1024 -> 6.11 V      code 2560 -> 3.03 V
#     code 1536 -> 5.08 V      code 3071 -> 2.01 V
#     code 2048 -> 4.00 V
#
# A straight line through those five points, worst residual 46 mV:
#
#     V = 8.147 V - 2.0027 mV * code
#
# Two consequences, and both matter:
#
# * **The output is unipolar.** It runs from +8.15 V down to zero and never
#   goes negative. Zero is at code 4068, near the top of the range -- not at
#   2048, where this board puts 4 V, i.e. 80% of the scanner's full input.
#   Parking at 2048 held the mirror hard against its stop, which is what made
#   the coil and the amplifier run hot.
# * **The mirror only deflects one way** from rest. That is fine for a light
#   sheet: align the optical axis to the middle of the sweep rather than to the
#   mirror's mechanical zero.
#
# Re-measure with tools/galvo_test.py if the board is ever swapped.
DAC_V_AT_CODE_0 = 8.147
DAC_V_PER_CODE = -0.0020027

#: What the scanner will accept. The generic 20 Kpps sets take +/-5 V
#: differential (200 kOhm in). Asking for more does not scan wider -- it
#: demands deflection the mirror does not have and leaves the servo grinding
#: against its end stop.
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

#: Code at full permitted deflection. Lower than DAC_ZERO_CODE, because
#: voltage falls as the code rises.
DAC_FULL_CODE = volts_to_code(SCANNER_INPUT_V)

#: Middle of the usable span, and so the natural centre for a symmetric sweep.
DAC_CENTER = (DAC_ZERO_CODE + DAC_FULL_CODE) // 2

#: Widest sweep that stays inside 0..SCANNER_INPUT_V. This is a *limit*, not
#: a default -- see DAC_SAFE_WIDTH.
DAC_MAX_WIDTH = DAC_ZERO_CODE - DAC_FULL_CODE

#: What the GUI starts with: about 1 V, a fifth of full deflection.
#:
#: Full deflection is the worst case the rig can produce -- maximum coil
#: current, maximum dissipation everywhere in the motor path -- and one
#: careless click on "Light sheet ON" is enough to reach it. A light sheet
#: needs a few degrees, not the mirror's whole travel, so there is no reason
#: for the default to sit anywhere near the limit. Widen it deliberately if a
#: wider sheet is really wanted, and watch the temperature while doing so.
DAC_SAFE_WIDTH = DAC_ZERO_CODE - volts_to_code(1.0)

#: Centre that puts DAC_SAFE_WIDTH between 0 V and full deflection.
DAC_SAFE_CENTER = DAC_ZERO_CODE - DAC_SAFE_WIDTH // 2


# --------------------------------------------------------------------------
# Speed limits
# --------------------------------------------------------------------------
# The voltage window above keeps every code legal; it says nothing about how
# fast the codes change. A full-width sweep with a big step and no dwell is a
# near-square wave at full deflection in the kHz range -- every value inside
# 0..5 V, the coil and driver overheating. So the sweep is held to:
#
# * at most GALVO_MAX_JUMP_CODES per point (~0.13 V), and
# * at most GALVO_MAX_SLEW_CODES_PER_MS (~1 V/ms): the full 5 V travel takes
#   at least 5 ms, so a full-width sweep tops out at a ~100 Hz triangle and a
#   1 V sweep at ~500 Hz.
#
# The firmware enforces the same two numbers on every DAC word (SPIRenderer.h);
# the plugin applies them too, so its settings say what really happens and an
# older firmware is protected as well. Provisional, chosen conservatively
# without the scanner's datasheet: raise both together, here and in the
# firmware, only against its large-signal bandwidth and RMS current rating.
GALVO_MAX_JUMP_CODES = 64
GALVO_MAX_SLEW_CODES_PER_MS = 500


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
        # The window runs from full deflection to 0 V; there is no negative
        # half on this board. Note the codes are inverted -- more volts is a
        # lower code -- so the bounds have to be sorted, not assumed.
        self.max_volts = max_volts
        bounds = (volts_to_code(abs(max_volts)), volts_to_code(0.0))
        self._code_lo, self._code_hi = min(bounds), max(bounds)
        self._serial = None
        self._qid = 0
        self._sheet: Dict[str, Any] = dict(
            center=DAC_CENTER, width=DAC_MAX_WIDTH, step=8, dwell_us=10,
            park=DAC_ZERO_CODE, snake=True, axis="Y",
        )

    # ------------------------------------------------------------------ #
    # Connection
    # ------------------------------------------------------------------ #
    def connect(self, configure: bool = True):
        """Open the port without resetting the board and apply the sweep settings.

        The port is opened with DTR/RTS held low (:func:`open_without_reset`),
        so the board keeps running and the first query is answered at once. If
        it is not -- the board is still booting -- wait ``boot_delay`` once and
        ask again.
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

        if configure:
            self.configure_sheet(**self._sheet)
        return self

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
    def configure_sheet(
        self,
        center: int = DAC_CENTER,
        width: int = DAC_MAX_WIDTH,
        step: int = 8,
        dwell_us: int = 10,
        park: int = DAC_ZERO_CODE,
        snake: bool = True,
        axis: str = "Y",
    ) -> bool:
        """Set up the 1D sweep. Returns True if every step was acknowledged.

        ``center`` and ``width`` describe the sweep in DAC counts; ``park`` is
        where the *other* axis is held. Sent as four short commands, the parked
        axis first: collapsing it makes the frame short, so every command after
        it is answered quickly.

        ``step`` is capped at :data:`GALVO_MAX_JUMP_CODES` and ``dwell_us``
        raised to :func:`min_dwell_us` -- the sweep never runs faster than the
        scanner is allowed to, whatever is asked for.

        ``axis`` selects which DAC output sweeps -- ``"Y"`` (DAC B) or ``"X"``
        (DAC A). Y is the firmware's fast axis and the natural choice, but a rig
        with a single scanner has only one output wired, and it may well be the
        other one. Nothing in the firmware tells you which; sweeping each in
        turn does.
        """
        axis = "X" if str(axis).upper().startswith("X") else "Y"
        self._sheet = dict(center=center, width=width, step=step,
                           dwell_us=dwell_us, park=park, snake=snake, axis=axis)

        fast, slow = (axis, "Y" if axis == "X" else "X")
        half = max(1, int(width) // 2)
        lo = self._clamp(int(center) - half)
        hi = self._clamp(int(center) + half)
        park = self._clamp(park)
        # Speed limits (see GALVO_MAX_JUMP_CODES): smaller steps, longer dwell.
        step = min(max(1, int(step)), GALVO_MAX_JUMP_CODES)
        dwell_us = max(int(dwell_us), min_dwell_us(step))

        steps = [
            {"task": "/galvo_act", f"{slow}_MIN": park, f"{slow}_MAX": park},
            {"task": "/galvo_act", f"STEP_{slow}": 1,
             f"STEP_{fast}": max(1, int(step))},
            {"task": "/galvo_act", f"{fast}_MIN": lo, f"{fast}_MAX": hi},
            {"task": "/galvo_act", "tPixelDwelltime": dwell_us,
             "SNAKE": bool(snake)},
        ]
        ok = True
        for payload in steps:
            reply = self.command(payload)
            ok = ok and bool(reply) and reply.get("status") == "success"
        return ok

    def light_sheet_on(self, **_ignored) -> bool:
        """Start sweeping.

        Accepts and ignores the ``frequency`` / ``amplitude`` keywords of
        :meth:`ESP32Controller.light_sheet_on`, so this object can stand in for
        the controller during acquisition. Those describe the ESP32's own DAC
        waveform and have no equivalent here -- the sweep geometry comes from
        :meth:`configure_sheet` instead.
        """
        if not self.configure_sheet(**self._sheet):
            return False
        reply = self.command({"task": "/galvo_act", "SINGLE": False})
        return bool(reply) and reply.get("status") == "success"

    def light_sheet_off(self) -> bool:
        """Stop sweeping and park both mirrors mid-range."""
        return self.park()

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
