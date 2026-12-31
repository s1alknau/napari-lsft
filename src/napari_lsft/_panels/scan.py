"""The scan itself: settings, start, progress and result."""

from __future__ import annotations

import time
from typing import Optional

import numpy as np
import psutil
from napari.utils.notifications import show_info
from qtpy.QtCore import QThread, Signal
from qtpy.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QProgressBar, QPushButton, QSpinBox,
)

from .._acquire import acquire_stack
from .._devices.galvo import sheet_max_hz, whole_sweeps
from .._reconstruction import reconstruct_colours
from .lasers import LINE_NAMES
from .recon_capillary import take_off_capillary
from .recon_data import RAW_STACK, add_volume, in_colour
from .recon_method import voxel_um
from .style import button


class _RotationMirror:
    """The real LSFT board, with a simulated camera following its rotation.

    For a dry run of the whole acquisition without a camera: every move goes
    to the real board (motor, lasers), and the same angle is applied to the
    simulated rig, so its frames are projections at the angles the motor
    really turned to -- and the stack reconstructs like a real one.
    Everything else is the real controller's.
    """

    def __init__(self, real, sim):
        self._real, self._sim = real, sim

    def __getattr__(self, name):
        return getattr(self._real, name)

    def laser_on(self, value=128, channel=1):
        self._real.laser_on(value=value, channel=channel)
        self._sim.laser_on(value=value, channel=channel)

    def laser_off(self, channel=1):
        self._real.laser_off(channel=channel)
        self._sim.laser_off(channel=channel)

    def rotate(self, degrees, *args, **kwargs):
        out = self._real.rotate(degrees, *args, **kwargs)
        self._sim.rotate(degrees)
        return out

    def rotate_steps(self, steps, *args, **kwargs):
        out = self._real.rotate_steps(steps, *args, **kwargs)
        self._sim.rotate(steps * 360.0 / self._real.steps_per_turn)
        return out


class AcquisitionWorker(QThread):
    progress = Signal(int, int)
    finished = Signal(object)  # np.ndarray stack (or path str), or a dict of them
    error = Signal(str)

    def __init__(self, controller, source, params):
        super().__init__()
        self.controller = controller
        self.source = source
        self.params = params

    def run(self):
        try:
            result = acquire_stack(
                self.controller, self.source,
                progress_callback=lambda i, n: self.progress.emit(i, n),
                **self.params,
            )
            self.finished.emit(result)
        except Exception as e:  # noqa: BLE001
            import traceback
            self.error.emit(f"{e}\n{traceback.format_exc()}")


class ScanCard(QGroupBox):
    """The scan itself: settings, start, progress and result."""

    def __init__(self, panel):
        super().__init__("Acquisition")
        self.panel = panel
        self._worker: Optional[AcquisitionWorker] = None
        form = QFormLayout(self)

        self.spin_nangles = QSpinBox()
        # A full turn by default: every plane is seen twice, which is what
        # lets the reconstruction find the axis, its tilt and any wobble.
        self.spin_nangles.setRange(2, 100000); self.spin_nangles.setValue(360)
        form.addRow("Frames:", self.spin_nangles)
        self.spin_astart = QDoubleSpinBox()
        self.spin_astart.setRange(-360, 360); self.spin_astart.setValue(0)
        self.spin_astart.setSuffix("°")
        self.spin_astop = QDoubleSpinBox()
        self.spin_astop.setRange(0, 720); self.spin_astop.setValue(360)
        self.spin_astop.setSuffix("°")
        row = QHBoxLayout()
        row.addWidget(self.spin_astart, 1)
        row.addWidget(QLabel("to"))
        row.addWidget(self.spin_astop, 1)
        form.addRow("Angles:", row)
        self.spin_settle = QDoubleSpinBox()
        self.spin_settle.setRange(0, 5); self.spin_settle.setValue(0.05)
        self.spin_settle.setSingleStep(0.01)
        self.spin_settle.setSuffix(" s")
        form.addRow("Settle time:", self.spin_settle)
        self.chk_colours = QCheckBox("One image per laser line")
        self.chk_colours.setChecked(True)
        self.chk_colours.setToolTip(
            "With several laser lines on: at every angle they light one after the "
            "other, with an image each. The result is one stack per colour. "
            "Unticked, all light at once and the colours are mixed in one image.\n"
            "The emission filter must block every line that is used.")
        form.addRow(self.chk_colours)
        self.chk_transpose = QCheckBox("Capillary lies left to right in the image")
        self.chk_transpose.setToolTip(
            "The reconstruction expects the capillary upright in the image "
            "(top to bottom). Tick this if it lies across; the images are then "
            "turned while scanning.")
        form.addRow(self.chk_transpose)

        row_out = QHBoxLayout()
        self.edit_out = QLineEdit("")
        self.edit_out.setPlaceholderText(".h5 or .zarr (optional)")
        b_browse = QPushButton("...")
        b_browse.clicked.connect(self._browse_out)
        row_out.addWidget(self.edit_out); row_out.addWidget(b_browse)
        form.addRow("Save raw to:", row_out)

        self.chk_reconstruct = QCheckBox("Reconstruct 3D volume after scan")
        self.chk_reconstruct.setChecked(True)
        form.addRow(self.chk_reconstruct)

        # The control widget puts these two in the footer.
        self.btn_acquire = button("Start scan", self.start, "primary")
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)

    @property
    def busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _browse_out(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save raw stack", "", "HDF5 (*.h5 *.hdf5);;Zarr (*.zarr)")
        if path:
            self.edit_out.setText(path)

    def _sheet_hz(self) -> float:
        """Sweeps per second the light sheet really makes; 0 if it has no length."""
        sheet = self.panel.sheet.settings()
        return round(min(sheet["hz"], sheet_max_hz(sheet["width"], sheet["rounding"])), 2)

    def _expose_whole_sweeps(self, lines) -> dict:
        """Set the exposure to whole sweeps of the light sheet and say so if that
        changes it. Returns {LASERid: milliseconds} for ``lines``.

        How the images are triggered does not matter: over whole sweeps every row
        collects the same light, wherever in the sweep it starts.
        """
        hz = self._sheet_hz() if self.panel.galvo is not None else 0
        changed = []

        def fit(ms, name):
            if hz <= 0:  # simulated, or a beam that stands still
                return ms
            whole = 1000 * whole_sweeps(ms / 1000, hz)
            if abs(whole - ms) > 0.051:  # more than the fields round
                changed.append(f"{name}{ms:g} to {whole:.4g} ms")
            return whole

        common = fit(self.panel.camera.spin_exposure.value(), "")
        self.panel.source.set_exposure(1000 * common)
        self.panel.camera.show_exposure(common)
        own = {c: fit(ms, f"{LINE_NAMES[c]} ")
               for c, ms in self.panel.lasers.exposures().items() if c in lines}
        self.panel.lasers.show_exposures(own)
        if changed:
            show_info(f"Exposure changed to whole sweeps of the light sheet "
                      f"({hz:g} Hz): {', '.join(changed)}.")
        return {c: own.get(c, common) for c in lines}

    def _use_galvo_trigger(self) -> bool:
        """Let the galvo board trigger the camera; False (and why) if not."""
        if self.panel.galvo is None:
            show_info("Trigger is set to Galvo, but no galvo board is connected.")
            return False
        if not self.panel.galvo.can_trigger:
            show_info("The galvo firmware cannot trigger the camera yet. Flash "
                      "the current one, or set Trigger to Software.")
            return False
        if self._sheet_hz() <= 0:
            show_info("Trigger is set to Galvo, but the light sheet has no length.")
            return False
        try:
            self.panel.source.use_trigger(self.panel.galvo.trigger_frame)
        except Exception as e:  # noqa: BLE001
            show_info(f"Galvo trigger could not be set up: {e}")
            return False
        return True

    def start(self):
        if self.panel.controller is None or self.panel.source is None:
            show_info("Connect both the ESP32 and the camera first.")
            return
        if self.busy:
            show_info("Acquisition already running.")
            return
        if self.panel.stage.busy:
            show_info("The stage is still moving.")
            return
        if not self.panel.lasers.lines_on():
            show_info("No laser line is on - the stack would be dark. "
                      "Switch at least one on in Illumination.")
            return
        if (self.panel.galvo is None
                and self.panel.camera.combo_source.currentData() != "simulated"):
            # Simulated images have their light sheet; real ones need the board.
            show_info("No galvo board is connected, so there is no light sheet. "
                      "Connect it first.")
            return

        if self.panel.galvo is not None:
            # The sweep the acquisition switches on is the one set here.
            self.panel.galvo.set_sheet(**self.panel.sheet.settings())

        # A simulated scan says which light sheet it was made with, so that the
        # reconstruction does not calculate with the real adapter's. The pixel
        # size is that of the objective in place now.
        sheet = getattr(self.panel.source, "light_sheet", None)
        pixel = self.panel.objective.for_scan()

        # From the longest wavelength to the shortest: it bleaches the least.
        lines = self.panel.lasers.lines_on()
        lines = {c: lines[c] for c in sorted(lines, key=LINE_NAMES.get, reverse=True)}
        colours = self.chk_colours.isChecked() and len(lines) > 1
        what = {"laser": " + ".join(LINE_NAMES[c] for c in lines)}
        if colours:  # so that its stacks are found again, also from files
            what["scan"] = time.strftime("%Y-%m-%d %H:%M:%S")

        # The step, not the end: right also for a file with fewer frames.
        first = self.spin_astart.value()
        what.update(angle_start=first, angle_step=(
            self.spin_astop.value() - first) / self.spin_nangles.value())

        def about(shape):
            return {**pixel(shape), **({"light_sheet": sheet} if sheet else {}), **what}

        params = dict(
            n_angles=self.spin_nangles.value(),
            angle_start=self.spin_astart.value(),
            angle_stop=self.spin_astop.value(),
            laser_lines=lines,
            one_by_one=colours,
            line_names=LINE_NAMES,
            auto_galvo=self.panel.galvo is not None,
            sheet=self.panel.galvo,
            settle=self.spin_settle.value(),
            output=self.edit_out.text().strip() or None,
            transpose=self.chk_transpose.isChecked(),
            about=about,
        )
        self.panel.camera.stop_live()  # the scan needs the camera to itself
        self._galvo_triggered = (self.panel.camera.combo_source.currentData() == "gxipy"
                                 and self.panel.camera.combo_trigger.currentData() == "galvo")
        if self._galvo_triggered and not self._use_galvo_trigger():
            return
        if hasattr(self.panel.source, "set_exposure"):
            try:
                exposures = self._expose_whole_sweeps(lines if colours else {})
            except Exception as e:  # noqa: BLE001 - e.g. cable pulled
                show_info(f"Exposure could not be set: {e}")
                self._release_trigger()
                return
            if colours:
                params["exposures"] = {c: 1000 * ms for c, ms in exposures.items()}
        self._reconstruct_after = self.chk_reconstruct.isChecked()
        self._acq_params = dict(params, measured=self.panel.objective.is_measured)

        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(params["n_angles"])
        self.progress_bar.setValue(0)
        self.btn_acquire.setEnabled(False)
        self.panel.stage.set_locked(True)

        controller = self.panel.controller
        if (self.panel.camera.combo_source.currentData() == "simulated"
                and self.panel.controller is not self.panel.source):
            controller = _RotationMirror(self.panel.controller, self.panel.source)
        self._worker = AcquisitionWorker(controller, self.panel.source, params)
        self._worker.progress.connect(lambda i, n: self.progress_bar.setValue(i))
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _after_acquisition(self):
        self.panel.stage.set_locked(False)
        # The scan has switched the light sheet off again.
        if self._acq_params["auto_galvo"] and self.panel.galvo is not None:
            self.panel.sheet.show_state("rest")
        if self._acq_params.get("exposures") and self.panel.source is not None:
            self.panel.camera.restore_exposure()
        self._release_trigger()

    def _release_trigger(self):
        if self._galvo_triggered and self.panel.source is not None:
            try:
                self.panel.source.use_trigger(None)  # live view needs no sheet
            except Exception as e:  # noqa: BLE001 - e.g. cable pulled
                show_info(f"Camera: {e}")

    def _on_finished(self, result):
        self.progress_bar.setVisible(False)
        self.btn_acquire.setEnabled(True)
        self._after_acquisition()

        stacks = result if isinstance(result, dict) else {None: result}
        first = next(iter(stacks.values()))
        if not isinstance(first, np.ndarray):
            show_info(f"Acquisition saved to {', '.join(map(str, stacks.values()))}")
            return

        shape = first.shape[1:]
        about = self._acq_params["about"](
            shape[::-1] if self._acq_params["transpose"] else shape)
        lasers = [None if c is None else LINE_NAMES[c] for c in stacks]
        if "LSFT live" in self.panel.viewer.layers:
            # Taken at another angle than the frame of the stack that is shown:
            # on top of each other they look like colours that do not fit.
            self.panel.viewer.layers["LSFT live"].visible = False
        for laser, stack in zip(lasers, stacks.values()):
            self.panel.viewer.add_image(
                stack, name=f"{RAW_STACK} {laser}" if laser else RAW_STACK,
                metadata={**about, "laser": laser} if laser else about, **in_colour(laser))
        if self._acq_params["measured"] and "pixel_um" not in about:
            show_info("The images have another size than when the pixel size was "
                      "measured (binning?): measure it again under Objective.")

        # The volume has the image's width twice, and it is there with and
        # without the capillary: a full-size image makes tens of gigabytes,
        # which would take napari down with it.
        n = len(stacks)
        need = 8.0 * n * first.shape[1] * first.shape[2] ** 2 + 8.0 * first.size
        free = psutil.virtual_memory().available
        raw = f"raw {first.shape}" + (f" in {n} colours" if n > 1 else "")
        if self._reconstruct_after and need > 0.8 * free:
            show_info(
                f"Acquired {raw}. Too large to reconstruct at "
                f"full size (about {need / 1e9:.0f} GB, {free / 1e9:.0f} GB free): use "
                "'Downsample' in the reconstruction panel, or more binning.")
        elif self._reconstruct_after:
            show_info("Reconstructing 3D volume...")
            infos = [{} for _ in stacks]
            volumes = reconstruct_colours(
                stacks.values(), infos,
                angle_start=self._acq_params["angle_start"],
                angle_stop=self._acq_params["angle_stop"],
                auto_center=True,
                correct_wobble=True,
            )
            info = infos[0]
            show_info(f"Axis {info.get('axis_offset_px', 0):+.2f} px, tilt "
                      f"{info.get('axis_tilt_px_per_row', 0):+.4f} px/row; "
                      f"{info.get('wobble', '')}"
                      + (f" - {info['axis_warning']}" if info.get("axis_warning") else ""))
            layers = [add_volume(self.panel.viewer, volume, voxel_um(about), laser)
                      for laser, volume in zip(lasers, volumes)]
            capillary = take_off_capillary(self.panel.viewer, layers)
            show_info(f"Done: {raw} -> volume {volumes[0].shape}; {capillary}")
        else:
            show_info(f"Acquired {raw}")

    def _on_error(self, msg):
        self.progress_bar.setVisible(False)
        self.btn_acquire.setEnabled(True)
        self._after_acquisition()
        show_info(f"Acquisition error: {msg}")
