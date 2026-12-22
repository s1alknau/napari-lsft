"""
Motorised XY stage and Z focus, in micrometres.

Three drives behind one interface (:class:`Stage`):

* :class:`MicroManagerStage` - a motorised microscope such as a Zeiss Axio
  Observer, through Micro-Manager's core (``pymmcore``). Whatever XY stage and
  focus drive the Micro-Manager configuration names is used.
* :class:`UC2Stage` - stepper motors on the X, Y and Z axes of a UC2 board,
  either the LSFT board itself or a UC2 board of its own.
* :class:`SimulatedStage` - no hardware.

Every move is checked against a window around the start point before anything
is sent: an objective driven into the chamber's glass is not repairable.
Connecting never moves anything by itself.
"""

from __future__ import annotations

import os
import threading
import time
from abc import ABC, abstractmethod
from typing import Callable, Dict, Optional

import numpy as np

AXES = ("X", "Y", "Z")


class StageError(RuntimeError):
    """The stage cannot do that; the message is meant for the user."""


class StageStopped(StageError):
    """A move was ended by :meth:`Stage.stop`."""


class Stage(ABC):
    """An XY stage, a focus drive, or both. All positions in micrometres."""

    #: Which of X, Y, Z this stage really has; set when connecting.
    axes: tuple = AXES
    #: Seconds without progress after which a move counts as failed.
    stall_s = 2.0
    #: How close to the target counts as arrived, in micrometres.
    tolerance_um = 1.0

    def __init__(self, range_xy_um: float = 2000.0, range_z_um: float = 100.0):
        self.range_um = {"X": range_xy_um, "Y": range_xy_um, "Z": range_z_um}
        self.start: Dict[str, float] = {}
        self._stopped = threading.Event()
        self._send = threading.Lock()

    # ---- to be provided by a drive ----
    @abstractmethod
    def _open(self) -> None:
        """Connect and set ``axes``. Must not move anything."""

    @abstractmethod
    def _close(self) -> None: ...

    @abstractmethod
    def _read(self) -> Dict[str, float]:
        """Current position of every axis in ``axes``."""

    @abstractmethod
    def _move(self, target: Dict[str, float], now: Dict[str, float]) -> float:
        """Start moving, return at once; gives the expected duration in s."""

    @abstractmethod
    def _halt(self) -> None: ...

    def _busy(self) -> Optional[bool]:
        """Whether it still moves; None if the drive cannot tell."""
        return None

    def describe(self) -> str:
        return type(self).__name__

    # ---- life cycle ----
    def connect(self) -> "Stage":
        try:
            self._open()
            self.set_start()
        except Exception:
            try:
                self._close()
            except Exception:  # noqa: BLE001 - the first error matters
                pass
            raise
        return self

    def close(self) -> None:
        self._close()

    # ---- limits ----
    def set_start(self) -> None:
        """Make the current position the centre of the allowed window."""
        self.start = self._read()

    def limits(self, axis: str):
        c, r = self.start[axis], self.range_um[axis]
        return c - r, c + r

    def check(self, target: Dict[str, float]) -> None:
        for axis, value in target.items():
            if axis not in self.axes:
                raise StageError(f"This stage has no {axis} axis.")
            lo, hi = self.limits(axis)
            if not np.isfinite(value) or value < lo - 1e-6 or value > hi + 1e-6:
                raise StageError(
                    f"{axis} = {value:.1f} µm is outside the allowed travel "
                    f"({lo:.1f} to {hi:.1f} µm). Nothing was moved.")

    # ---- motion ----
    def position(self) -> Dict[str, float]:
        return self._read()

    def arm(self) -> None:
        """Forget an earlier stop. Call when a new user action begins."""
        self._stopped.clear()

    def stop(self) -> None:
        """Halt all axes; the action in progress ends with StageStopped."""
        self._stopped.set()
        with self._send:  # never overtaken by a move that is being sent
            self._halt()

    def wait(self, seconds: float) -> None:
        if self._stopped.wait(seconds):
            raise StageStopped("Stopped.")

    def move_by(self, on_position: Optional[Callable] = None, **delta: float):
        now = self._read()
        for axis in delta:
            if axis not in now:
                raise StageError(f"This stage has no {axis} axis.")
        return self.move_to(on_position, **{a: now[a] + d for a, d in delta.items()})

    def move_to(self, on_position: Optional[Callable] = None, **target: float):
        """Move and wait until it is there. Returns the final position."""
        self.check(target)
        now = self._read()
        # Also from a sane place: a board that lost its count (reset) reports
        # a position outside the window and must not be trusted to move.
        for axis in target:
            lo, hi = self.limits(axis)
            if not lo - self.tolerance_um <= now[axis] <= hi + self.tolerance_um:
                raise StageError(
                    f"{axis} reads {now[axis]:.1f} µm, outside the allowed travel. "
                    "Was it moved by hand or restarted? Check it, then press "
                    "'Start point here'.")
        with self._send:
            if self._stopped.is_set():
                raise StageStopped("Stopped.")
            expected = self._move(dict(target), now)
        t0 = changed = time.monotonic()
        while True:
            self.wait(0.05)
            last, now = now, self._read()
            if on_position is not None:
                on_position(now)
            t = time.monotonic()
            if any(abs(now[a] - last[a]) > 1e-3 for a in now):
                changed = t
            there = all(abs(now[a] - v) <= self.tolerance_um for a, v in target.items())
            busy = self._busy()
            if there and not busy:
                return now
            idle = busy is False and t - t0 > 0.5 and t - changed > 0.3
            late = t - changed > self.stall_s and t - t0 > expected + self.stall_s
            if idle or late:
                with self._send:
                    self._halt()
                raise StageError(self._not_there(target, now))

    def _not_there(self, target, now) -> str:
        off = ", ".join(f"{a} is at {now[a]:.1f} instead of {v:.1f} µm"
                        for a, v in target.items()
                        if abs(now[a] - v) > self.tolerance_um)
        return f"The stage did not arrive: {off or 'it still reports moving'}."


# --------------------------------------------------------------------------- #
# Zeiss (or any other microscope) through Micro-Manager
# --------------------------------------------------------------------------- #

class MicroManagerStage(Stage):
    """The XY stage and focus drive of a Micro-Manager configuration.

    For a Zeiss Axio Observer the configuration uses the ``ZeissCAN29``
    adapter. ``core`` replaces the real core in tests.
    """

    def __init__(self, config: str, mm_dir: str = r"C:\Program Files\Micro-Manager-2.0",
                 core=None, **kwargs):
        super().__init__(**kwargs)
        self.config, self.mm_dir = config, mm_dir
        self._core = core
        self._xy = self._z = ""

    def _open(self):
        if self._core is None:
            self._core = self._make_core()
        try:
            self._core.loadSystemConfiguration(self.config)
        except Exception as e:  # noqa: BLE001 - the core raises plain errors
            raise StageError(
                f"Micro-Manager could not load the configuration: {e}\n"
                "Close ZEN and Micro-Manager first; only one program can use "
                f"the microscope. ({self._api()})") from e
        self._xy = self._core.getXYStageDevice() or ""
        self._z = self._core.getFocusDevice() or ""
        self.axes = (("X", "Y") if self._xy else ()) + (("Z",) if self._z else ())
        if not self.axes:
            raise StageError("The configuration has neither an XY stage nor a "
                             "focus drive. Add them in Micro-Manager's Hardware "
                             "Configuration Wizard.")

    def _make_core(self):
        try:
            import pymmcore
        except ImportError as e:
            raise StageError(
                "pymmcore is not installed. Run `pip install pymmcore` in the "
                "environment of napari; its version must fit the installed "
                "Micro-Manager.") from e
        if not os.path.isfile(self.config):
            raise StageError(f"Configuration file not found: {self.config or '(none)'}")
        if not os.path.isdir(self.mm_dir):
            raise StageError(f"Micro-Manager folder not found: {self.mm_dir or '(none)'}")
        # The adapters load further DLLs from the Micro-Manager folder.
        if self.mm_dir not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = self.mm_dir + os.pathsep + os.environ.get("PATH", "")
        core = pymmcore.CMMCore()
        core.setDeviceAdapterSearchPaths([self.mm_dir])
        return core

    def _api(self) -> str:
        try:
            return self._core.getAPIVersionInfo()
        except Exception:  # noqa: BLE001
            return "interface version unknown"

    def _close(self):
        if self._core is not None:
            self._core.unloadAllDevices()

    def _read(self):
        pos = {}
        if self._xy:
            pos["X"], pos["Y"] = map(float, self._core.getXYPosition(self._xy))
        if self._z:
            pos["Z"] = float(self._core.getPosition(self._z))
        return pos

    def _move(self, target, now):
        if "X" in target or "Y" in target:
            self._core.setXYPosition(self._xy, float(target.get("X", now["X"])),
                                     float(target.get("Y", now["Y"])))
        if "Z" in target:
            self._core.setPosition(self._z, float(target["Z"]))
        return 0.0  # the core tells when it is done

    def _busy(self):
        return any(self._core.deviceBusy(d) for d in (self._xy, self._z) if d)

    def _halt(self):
        errors = []
        for dev in (self._z, self._xy):
            if dev:
                try:
                    self._core.stop(dev)
                except Exception as e:  # noqa: BLE001 - still stop the other
                    errors.append(str(e))
        if errors:
            raise StageError("Stop failed: " + "; ".join(errors))

    def describe(self):
        return ", ".join(x for x in (self._xy, self._z) if x)


# --------------------------------------------------------------------------- #
# Stepper motors on a UC2 board
# --------------------------------------------------------------------------- #

class UC2Stage(Stage):
    """Steppers on the X, Y, Z axes of a UC2 board, over UC2-REST.

    Parameters
    ----------
    um_per_step : dict
        Travel per (micro)step for each axis; negative reverses the direction,
        0 or missing means the axis is not used. This is the scale of the
        safety limits too, so it has to be right.
    controller : ESP32Controller, optional
        Share this connection (the LSFT board). It stays open on close.
    port : str, optional
        Serial port of a UC2 board of its own, if ``controller`` is None.
    speed, acceleration : int
        In steps/s and steps/s^2.
    """

    _ID = {"X": 1, "Y": 2, "Z": 3}

    def __init__(self, um_per_step: Dict[str, float], controller=None,
                 port: Optional[str] = None, speed: int = 1000,
                 acceleration: int = 5000, **kwargs):
        super().__init__(**kwargs)
        self.um_per_step = {a: float(v) for a, v in um_per_step.items() if v}
        self.axes = tuple(a for a in AXES if a in self.um_per_step)
        self.speed, self.acceleration = int(speed), int(acceleration)
        self._controller, self._own, self._port = controller, controller is None, port
        self._done: Optional[bool] = None
        if self.axes:
            self.tolerance_um = 0.51 * max(abs(v) for v in self.um_per_step.values())

    def _open(self):
        if not self.axes:
            raise StageError("Enter the travel per step (µm/step) of the motors first.")
        if self._own:
            from .lsft_board import ESP32Controller, ESP32NotAvailable
            try:
                self._controller = ESP32Controller(serialport=self._port).connect()
            except ESP32NotAvailable as e:
                raise StageError(str(e)) from e
        if not self._controller.is_connected:
            raise StageError("No UC2 board answered on this port.")
        actual = self._controller.actual_port
        if self._own and actual and self._port and actual.upper() != self._port.upper():
            # UC2-REST silently takes another board if this one stays silent.
            raise StageError(f"No UC2 board on {self._port} ({actual} answered instead).")

    def _close(self):
        if self._own and self._controller is not None:
            self._controller.close()
            self._controller = None

    def _steps(self) -> Dict[str, int]:
        """Step counters. Not motor.get_position(): that returns zeros when
        the board does not answer, which would look like a real position."""
        for _ in range(3):
            r = self._controller.client.post_json(
                "/motor_get", {"task": "/motor_get", "position": True},
                getReturn=True, nResponses=1, timeout=1)
            if isinstance(r, (list, tuple)) and r:
                r = r[0]
            if isinstance(r, dict) and "motor" in r:
                found = {s["stepperid"]: s for s in r["motor"].get("steppers", [])}
                mine = [found.get(self._ID[a]) for a in self.axes]
                if all(m is not None and "position" in m for m in mine):
                    done = [m.get("isDone") for m in mine]
                    self._done = None if None in done else all(done)
                    return {a: int(m["position"]) for a, m in zip(self.axes, mine)}
        raise StageError("The UC2 board does not report its position.")

    def _read(self):
        return {a: n * self.um_per_step[a] for a, n in self._steps().items()}

    def _busy(self):
        return None if self._done is None else not self._done

    def _move(self, target, now):
        steps = [0, 0, 0, 0]  # A, X, Y, Z; A is the capillary and stays put
        for axis, value in target.items():
            steps[self._ID[axis]] = int(round((value - now[axis]) / self.um_per_step[axis]))
        if not any(steps):
            return 0.0
        self._controller.client.motor.move_xyza(
            steps=tuple(steps), speed=(0,) + (self.speed,) * 3,
            acceleration=(self.acceleration,) * 4,
            is_absolute=False, is_blocking=False)
        return max(map(abs, steps)) / self.speed + self.speed / self.acceleration

    def _halt(self):
        # One by one: a stop without an axis would halt the capillary as well.
        for axis in self.axes:
            self._controller.client.motor.stop(axis=axis)

    def _not_there(self, target, now):
        return (super()._not_there(target, now) + " Is the axis enabled in the "
                "board's firmware, and does the motor driver have power?")

    def describe(self):
        port = getattr(self._controller, "actual_port", None) or "UC2 board"
        return f"{port}: " + ", ".join(self.axes) + " motors"


# --------------------------------------------------------------------------- #
# Simulation
# --------------------------------------------------------------------------- #

class SimulatedStage(Stage):
    """Moves at a finite speed. Attached to a
    :class:`~napari_lsft._devices.simulate.SimulatedRig` it shifts and defocuses its
    images; they are sharp at ``Z = focus_um``."""

    focus_um = 30.0

    def __init__(self, speed_um_s: float = 1000.0, **kwargs):
        super().__init__(**kwargs)
        self.speed_um_s = float(speed_um_s)
        self._from = dict.fromkeys(AXES, 0.0)
        self._to = dict(self._from)
        self._t0 = time.monotonic()

    def _open(self): ...

    def _close(self): ...

    def _read(self):
        way = (time.monotonic() - self._t0) * self.speed_um_s
        return {a: self._from[a] + float(np.clip(self._to[a] - self._from[a], -way, way))
                for a in AXES}

    def _busy(self):
        now = self._read()
        return any(abs(now[a] - self._to[a]) > 1e-9 for a in AXES)

    def _move(self, target, now):
        self._from, self._to, self._t0 = dict(now), {**now, **target}, time.monotonic()
        return max(abs(self._to[a] - now[a]) for a in AXES) / self.speed_um_s

    def _halt(self):
        self._from = self._to = self._read()

    def describe(self):
        return f"sharp at Z = {self.focus_um:.0f} µm"


# --------------------------------------------------------------------------- #
# Autofocus
# --------------------------------------------------------------------------- #

def sharpness(frame: np.ndarray) -> float:
    """Mean squared gradient of the lightly smoothed image."""
    from scipy.ndimage import gaussian_filter
    img = gaussian_filter(np.asarray(frame, dtype=np.float32), 1.0)
    gy, gx = np.gradient(img)
    return float(np.mean(gx * gx + gy * gy))


def autofocus(stage: Stage, grab: Callable[[], np.ndarray], half_range_um: float,
              step_um: float, settle: float = 0.1,
              on_position: Optional[Callable] = None,
              progress: Optional[Callable[[int, int], None]] = None):
    """Step through Z around the current position and go to the sharpest plane.

    Returns ``(z_best, z_values, scores)``. Without a clear maximum inside the
    range the focus goes back to where it was and StageError is raised. After
    a stop it stays where it is.
    """
    z0 = stage.position()["Z"]
    n = max(2, int(round(half_range_um / step_um)))
    zs = z0 + step_um * np.arange(-n, n + 1)
    stage.check({"Z": float(zs[0])})  # all of it, before the first move
    stage.check({"Z": float(zs[-1])})
    try:
        scores = []
        for i, z in enumerate(zs):  # always upwards: no backlash in between
            stage.move_to(on_position, Z=float(z))
            stage.wait(settle)
            scores.append(sharpness(grab()))
            if progress is not None:
                progress(i + 1, len(zs))
        scores = np.array(scores)
        k = int(np.argmax(scores))
        if not 0 < k < len(zs) - 1:
            raise StageError("Autofocus: the image is sharpest at the end of the "
                             "range or beyond. Focus roughly by hand or use a "
                             "larger range.")
        if scores[k] < 1.1 * np.median(scores):
            raise StageError("Autofocus: no plane is clearly sharper. Is the "
                             "light on and the sample in the image?")
        a, b, c = scores[k - 1:k + 2]
        shift = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c < 0 else 0.0
        best = float(zs[k] + np.clip(shift, -0.5, 0.5) * step_um)
        stage.move_to(on_position, Z=float(zs[k - 1]))  # approach from below
        stage.move_to(on_position, Z=best)
        return best, zs, scores
    except StageStopped:
        raise
    except Exception:
        try:
            stage.move_to(on_position, Z=float(z0))
        except StageError:
            pass  # report the first problem
        raise
