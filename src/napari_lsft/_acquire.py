"""
LSFT acquisition orchestration for the "control in the plugin" architecture.

The plugin drives the ESP32 itself (laser / LED / galvo / rotation, via
:class:`napari_lsft._devices.lsft_board.ESP32Controller`) and pulls camera frames from a
swappable :class:`napari_lsft._devices.camera.FrameSource` (ImSwitch over HTTP, a
Socket.IO stream, or a Daheng camera directly).

Sequence (step-and-shoot, one sharp frame per rotation angle):

    [optional] translate the stage        (off by default)
    galvo on   -> light sheet formed       (auto; can be disabled)
    laser on
    for each angle:  rotate by d_theta  ->  settle  ->  grab one frame
    laser off
    galvo off

With ``one_by_one`` every laser line gets its own frame at every angle, before
the capillary turns on: a stack per colour, recorded at practically the same
time.

Returns a ``(n_angles, height, width)`` stack ready for napari-lsft
reconstruction.
"""

from __future__ import annotations

import os
import time
from typing import Callable, Optional

import numpy as np


def acquire_stack(
    controller,
    source,
    n_angles: int,
    angle_start: float = 0.0,
    angle_stop: float = 180.0,
    laser_value: int = 128,
    laser_channel: int = 1,
    laser_lines: Optional[dict] = None,
    auto_galvo: bool = True,
    galvo_freq: float = 10.0,
    galvo_amplitude: float = 1.0,
    sheet=None,
    settle: float = 0.05,
    rotate_speed: int = 15000,
    move_stage: Optional[dict] = None,
    transpose: bool = False,
    output: Optional[str] = None,
    about: Optional[Callable[[tuple], dict]] = None,
    return_stack: bool = True,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    one_by_one: bool = False,
    line_names: Optional[dict] = None,
    exposures: Optional[dict] = None,
):
    """Record a rotational light-sheet stack.

    Parameters
    ----------
    controller : ESP32Controller
        Connected controller for laser / galvo / rotation.
    source : FrameSource
        Opened frame source for the camera.
    n_angles : int
        Number of rotation steps / frames.
    angle_start, angle_stop : float
        Rotation range in degrees (180 fully covers the disk for the
        signed-radius reconstruction).
    laser_value : int
        Laser power 0-255 (PWM handled in firmware).
    laser_lines : dict, optional
        ``{LASERid: power}`` for every line to run during the scan. The four
        PWM channels are independent, so any combination can be lit at once --
        which single ``laser_channel``/``laser_value`` arguments cannot express.
        Defaults to ``{laser_channel: laser_value}``.
    sheet : object, optional
        Device that forms the light sheet, exposing ``light_sheet_on`` and
        ``light_sheet_off``. Defaults to ``controller``; pass a
        :class:`~napari_lsft._devices.galvo.GalvoScanner` when the sweep lives on the
        separate UC2 galvo board rather than on the ESP32's own DAC.
    auto_galvo : bool
        Activate the galvo light sheet before rotating and stop it after.
    galvo_freq, galvo_amplitude : float
        Galvo sweep parameters used to form the sheet.
    settle : float
        Seconds to wait after each move before grabbing a frame.
    move_stage : dict, optional
        Optional pre-scan stage translation, e.g. ``{"x": 100}`` (off by
        default). Only applied if given.
    transpose : bool
        Swap frame axes so axis1 = X (capillary), axis2 = Y_lab.
    output : str, optional
        If given, raw frames are written incrementally to this HDF5/Zarr path
        (by extension), one angle at a time - crash-safe and RAM-friendly for
        long scans.
    about : callable, optional
        ``about(shape of a camera image)`` returns what to store with the
        frames in ``output``, such as ``{"pixel_um": 0.96}``.
    return_stack : bool
        If True (default), also return the full stack in memory. Set False for
        very large scans that are streamed to ``output`` instead.
    progress_callback : callable, optional
        Called with ``(current, total)`` after each angle.
    one_by_one : bool
        Light the ``laser_lines`` one after the other, a frame each, in the
        order given. The result is then a dictionary ``{LASERid: stack or
        path}``; every colour goes into a file of its own.
    line_names : dict, optional
        ``{LASERid: name}`` such as ``"488 nm"``, for the files' names.
    exposures : dict, optional
        ``{LASERid: microseconds}`` with ``one_by_one``, for a camera that can
        set its exposure (``source.set_exposure``).

    Returns
    -------
    np.ndarray or str or None
        The ``(n_angles, height, width)`` stack if ``return_stack`` else the
        ``output`` path (or None if neither).
    """
    sweep = angle_stop - angle_start
    step_deg = sweep / n_angles

    # Plan the scan in whole motor steps where the controller can do it. The
    # axis cannot resolve finer than one step, so rounding each increment on
    # its own only scatters the frames around the intended angles; distributing
    # the total across the scan keeps every frame within half a step of where
    # it belongs, however many angles are requested.
    steps_per_turn = getattr(controller, "steps_per_turn", 0)
    increments = None
    if steps_per_turn and hasattr(controller, "rotate_steps"):
        total_steps = round(sweep / 360.0 * steps_per_turn)
        plan = [round(i * total_steps / n_angles) for i in range(n_angles)]
        increments = [plan[i] - plan[i - 1] for i in range(1, n_angles)]

    def advance(index):
        """Move from frame ``index - 1`` to frame ``index``."""
        if increments is not None:
            controller.rotate_steps(increments[index - 1], speed=rotate_speed,
                                    blocking=True)
        else:
            controller.rotate(step_deg, speed=rotate_speed, blocking=True)

    lines = dict(laser_lines) if laser_lines else {laser_channel: laser_value}
    # One stack per key; None: all lines at once.
    colours = list(lines) if one_by_one else [None]
    names = {c: (line_names or {}).get(c, f"laser {c}") for c in lines}

    writers = {}
    if output is not None:
        from ._writer import IncrementalStackWriter
        for c in colours:
            path = output if c is None else _with_name(output, names[c])
            writers[c] = IncrementalStackWriter(path, n_frames=n_angles)

    # Optional stage translation (off by default).
    if move_stage:
        controller.move_xyz(
            x=move_stage.get("x", 0),
            y=move_stage.get("y", 0),
            z=move_stage.get("z", 0),
            is_absolute=move_stage.get("is_absolute", False),
        )

    # Light sheet on before rotating so it exists for the whole scan.
    sheet = controller if sheet is None else sheet
    if auto_galvo:
        sheet.light_sheet_on(frequency=galvo_freq, amplitude=galvo_amplitude)
        if settle > 0:
            time.sleep(settle)

    # A camera that only hands out its latest image may have exposed it with
    # the line before: give it the settle time again.
    after_switch = 0.005 if getattr(source, "exposes_on_request", False) else settle

    def grab(colour):
        """A frame; for one colour, with only its line on."""
        if colour is None:
            return np.asarray(source.get_frame())
        if exposures and colour in exposures:
            source.set_exposure(exposures[colour])
        controller.laser_on(value=lines[colour], channel=colour)
        try:
            if after_switch > 0:
                time.sleep(after_switch)
            return np.asarray(source.get_frame())
        finally:
            controller.laser_off(channel=colour)

    frames = {c: [] for c in colours} if return_stack else None
    try:
        for channel, value in lines.items():
            if one_by_one:  # they may be on from adjusting
                controller.laser_off(channel=channel)
            else:
                controller.laser_on(value=value, channel=channel)
        for i in range(n_angles):
            if i > 0:  # first frame at the start angle, then advance
                advance(i)
            if settle > 0:
                time.sleep(settle)
            for c in colours:
                frame = grab(c)
                writer = writers.get(c)
                if writer is not None and i == 0:
                    if about is not None:
                        writer.attrs.update(about(frame.shape))
                    if c is not None:
                        writer.attrs["laser"] = names[c]
                if transpose:
                    frame = frame.T
                if writer is not None:
                    writer.append(frame)
                if frames is not None:
                    frames[c].append(frame)
            if progress_callback:
                progress_callback(i + 1, n_angles)
    finally:
        for channel in lines:
            controller.laser_off(channel=channel)
        if auto_galvo:
            sheet.light_sheet_off()
        for writer in writers.values():
            writer.close()

    result = {}
    for c in colours:
        # One after the other, and the frames let go: half the memory.
        result[c] = (np.stack(frames.pop(c), axis=0) if frames is not None
                     else writers[c].path if c is not None and writers else output)
    return result if one_by_one else result[None]


def _with_name(path: str, name: str) -> str:
    """``scan.h5`` -> ``scan_488nm.h5``."""
    stem, ending = os.path.splitext(str(path))
    return f"{stem}_{name.replace(' ', '')}{ending}"
