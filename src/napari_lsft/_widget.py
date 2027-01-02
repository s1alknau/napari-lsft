"""
napari widget for LSFT reconstruction.

Provides a Qt-based GUI for loading rotational light-sheet data,
configuring reconstruction parameters, and visualizing the result.

This file puts the cards together and runs the reconstruction; each card lives
in its own file, ``_panels/recon_*.py``.
"""

import traceback
from typing import Optional

import napari
import numpy as np
from napari.utils.notifications import show_info
from qtpy.QtCore import QThread, Signal
from qtpy.QtWidgets import QVBoxLayout, QWidget

from ._panels.progress import ProgressDisplay
from ._panels.recon_axis import AxisSettings
from ._panels.recon_capillary import CapillaryCard, take_off_capillary
from ._panels.recon_colours import ColourCard
from ._panels.recon_contrast import ContrastCard
from ._panels.recon_data import DataCard, add_volume
from ._panels.recon_method import MethodCard
from ._panels.recon_model import ModelCard
from ._panels.recon_output import OutputSettings
from ._panels.recon_save import SaveCard, volume_layer
from ._panels.recon_show import ShowCard
from ._panels.style import (Collapsible, build_tabbed_panel, button, finish_panel, label,
                            set_role, status_text)
from ._panels.tooltips import slow_tooltips
from ._reconstruction import reconstruct_colours


class ReconstructionWorker(QThread):
    """Run reconstruction in a background thread."""

    progress = Signal(int, int, str)  # current, total, step
    finished = Signal(object)  # a list of volumes
    error = Signal(str)

    def __init__(self, stacks, params):
        super().__init__()
        self.stacks = stacks
        self.params = params

    def run(self):
        try:
            volumes = reconstruct_colours(
                self.stacks,
                progress_callback=self._on_progress,
                **self.params,
            )
            self.finished.emit(volumes)
        except Exception as e:
            self.error.emit(f"{e}\n{traceback.format_exc()}")

    def _on_progress(self, current, total, stage=""):
        self.progress.emit(int(current), int(total), str(stage))


def _summary(infos: list, lasers: list, pixel_um: float) -> str:
    """What was found and done, for the message at the end."""
    info = infos[0]
    parts = []
    if "axis_offset_px" in info:
        warning = f" - {info['axis_warning']}" if info.get("axis_warning") else ""
        parts.append(f"axis {info['axis_offset_px']:+.2f} px, tilt "
                     f"{info['axis_tilt_px_per_row']:+.4f} px/row{warning}")
    if info.get("method"):
        parts.append(info["method"]
                     + (f" on {info['device']}" if info.get("device") else ""))
    if isinstance(info.get("attenuation"), dict):
        parts.append(f"attenuation estimated "
                     f"{info['attenuation']['mu'] * 100 / pixel_um:.2f}/100 µm")
    parts += [f"{laser} against {lasers[0]}: {i['colour_shift']}"
              + ("" if i["colour_shift"].via is None else
                 f" (over {lasers[i['colour_shift'].via]})")
              for laser, i in zip(lasers[1:], infos[1:]) if i.get("colour_shift")]
    parts += [info[key] for key in ("wobble", "normalize") if info.get(key)]
    return "; ".join(parts)


class LSFTReconstructionWidget(QWidget):
    """
    napari widget for Light Sheet Fluorescence Tomography reconstruction.

    One tab calculates 3D volumes from rotational light-sheet data, directly or
    with the multi-view fusion; the other one shows, saves and exports them.
    """

    def __init__(self, napari_viewer: napari.Viewer):
        super().__init__()
        self.viewer = napari_viewer
        self._worker: Optional[ReconstructionWorker] = None
        self._infos: list = []

        self.data = DataCard(napari_viewer)
        self.method = MethodCard()
        self.axis = AxisSettings(self.data)
        self.colours = ColourCard(self.data)
        self.output = OutputSettings()
        self.contrast = ContrastCard(napari_viewer)
        self.capillary = CapillaryCard(napari_viewer)
        self.show_card = ShowCard(napari_viewer)
        self.model = ModelCard(napari_viewer)
        self.save = SaveCard(napari_viewer)
        self.progress = ProgressDisplay(self)
        self.btn_reconstruct = button("Reconstruct", self.start, "primary")
        self.lbl_result = label("", "hint")
        self._build_ui()
        self.data.stack_changed.connect(self._stack_changed)
        self.output.spin_downsample.valueChanged.connect(self._show_result_size)
        self.output.spin_output_size.valueChanged.connect(self._show_result_size)
        self._stack_changed()
        slow_tooltips(self)

    def _build_ui(self):
        head, self.tabs, pages, footer = build_tabbed_panel(self, ("Calculate", "View and export"))
        head.addWidget(label("LSFT Reconstruction", "title"))
        self.lbl_volume = label("", "hint")
        cards = (
            # From the raw stack to the volume.
            (self.data, self.method, self.colours,
             Collapsible("Rotation axis and corrections", self.axis),
             self.method.details_card,
             Collapsible("Size and filters", self.output)),
            # What is done with a finished volume.
            (self.lbl_volume, label("Prepare", "heading"), self.contrast, self.capillary,
             label("Save", "heading"), self.save, self.show_card, self.model),
        )
        for (content, layout), of_tab in zip(pages, cards):
            for card in of_tab:
                layout.addWidget(card)
            layout.addStretch()
            finish_panel(content)

        # Always in reach, wherever the panel is scrolled to.
        self._start = set_role(QWidget(), "plain")
        row = QVBoxLayout(self._start)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.lbl_result)
        row.addWidget(self.btn_reconstruct)
        for w in (self.progress.bar, self.progress.text, self._start):
            footer.addWidget(w)
        self._footer = footer.parentWidget()
        self.tabs.currentChanged.connect(self._show_footer)
        self._show_footer()

        layers = self.viewer.layers
        for event in (layers.events.inserted, layers.events.removed,
                      layers.selection.events.active):
            event.connect(self._show_volume)
        self._show_volume()

    def _show_footer(self, *_):
        """The button belongs to the calculation; its progress is seen on both tabs."""
        calculate = self.tabs.currentIndex() == 0
        self._start.setVisible(calculate)
        self._footer.setVisible(calculate or not self.btn_reconstruct.isEnabled())

    def _show_volume(self, *_):
        """Which volume the cards for a finished one work on."""
        layer = volume_layer(self.viewer)
        self.lbl_volume.setText(
            "No volume yet: calculate one first." if layer is None else
            f"Volume: <b>{layer.name}</b>. For another one, select it in the layer list.")

    def _stack_changed(self):
        self.method.follow_scan(self.data.light_sheet, *self.data.pixel_size)
        self._show_result_size()

    def _show_result_size(self, *_):
        """How large the volume gets, seen before the calculation starts."""
        layer = self.data.layer
        self.lbl_result.setVisible(layer is not None)
        if layer is None:
            return
        frame = layer.data.shape[-2:]
        if self.output.problem(frame):
            what = status_text("warn", "Too small", self._size_text(frame))
        else:
            what = "Result: " + self._size_text(frame)
        self.lbl_result.setText(what)

    def _size_text(self, frame) -> str:
        text = " x ".join(map(str, self.output.volume_shape(frame))) + " voxels"
        factor = self.output.spin_downsample.value()
        return text + (f" (Downsample {factor:.2f})" if factor < 1 else "")

    def start(self):
        if self._worker is not None and self._worker.isRunning():
            show_info("Reconstruction already running.")
            return
        data = self.data.stack()
        if data is None:
            return
        problem = (self.output.problem(data.shape[-2:])
                   or self.method.problem(data.shape[-1]))
        if problem:
            show_info(problem)
            return
        self._pixel_um = self.method.pixel_um
        self._voxel_um = self._pixel_um / self.output.spin_downsample.value()
        angle_start, angle_stop = self.data.angles()
        layers = self.data.chosen()
        self._lasers = [layer.metadata.get("laser") for layer in layers]
        stacks = ([data] if len(layers) == 1 else
                  [layer.data[self.data.frames] for layer in layers])
        self._infos = [{} for _ in stacks]
        fusion = self.method.fusion()
        params = dict(angle_start=angle_start, angle_stop=angle_stop,
                      **self.axis.params(), **self.output.params(),
                      fusion=fusion, infos=self._infos,
                      colour_shifts=self.colours.shifts(),
                      # A GPU crash must not block the GPU for all of napari.
                      own_process=fusion is not None and fusion.device != "cpu")

        self.progress.start()
        self.btn_reconstruct.setEnabled(False)
        self._worker = ReconstructionWorker(stacks, params)
        self._worker.progress.connect(self.progress.update)
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_finished(self, volumes):
        took = self.progress.elapsed()
        self._stopped()
        several = len(volumes) > 1
        layers = [add_volume(self.viewer, volume, self._voxel_um, laser if several else None)
                  for volume, laser in zip(volumes, self._lasers)]
        capillary = take_off_capillary(self.viewer, layers)
        colours = f" in {len(volumes)} colours" if several else ""
        if several:
            self.colours.show_found(self._lasers, self._infos)
        show_info(
            f"Reconstruction complete{colours}: {volumes[0].shape} "
            f"(X={volumes[0].shape[0]}, Y={volumes[0].shape[1]}, Z={volumes[0].shape[2]}); "
            f"{_summary(self._infos, self._lasers, self._pixel_um)}; "
            f"{capillary}; took {took}")

    def _stopped(self):
        self.progress.stop()
        self.btn_reconstruct.setEnabled(True)
        self._show_footer()

    def _on_error(self, msg):
        self._stopped()
        show_info(f"Reconstruction error: {msg}")
