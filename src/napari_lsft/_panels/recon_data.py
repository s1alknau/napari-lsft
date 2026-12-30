"""Which stack to reconstruct."""

from typing import Optional

import numpy as np
from napari.layers import Image
from napari.utils.notifications import show_info
from qtpy.QtCore import QSignalBlocker, Signal
from qtpy.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel,
)

from .._reconstruction import display_limits, frames_between
from .style import button, label, status_text

#: Layer names: what a scan delivers and what is calculated from it. napari
#: appends a number to the second one of a name.
RAW_STACK = "LSFT raw stack"
VOLUME = "LSFT Reconstruction"


#: Colours for scans with several laser lines; others keep "magma".
COLORMAPS = {"405 nm": "blue", "488 nm": "green", "532 nm": "magenta", "632 nm": "yellow"}


def in_colour(laser) -> dict:
    """How a layer of one colour is shown, so that the others shine through."""
    return ({"colormap": COLORMAPS[laser], "blending": "additive"}
            if laser in COLORMAPS else {})


def add_volume(viewer, volume, voxel_um, laser=None):
    """Show a calculated volume, in 3D."""
    layer = viewer.add_image(volume, **{
        "name": f"{VOLUME} {laser}" if laser else VOLUME, "rendering": "mip",
        "metadata": {"voxel_um": voxel_um}, "colormap": "magma",
        "contrast_limits": display_limits(volume), **in_colour(laser)})
    layer.contrast_limits_range = (0, 1)  # the slider's full travel
    if viewer.dims.ndisplay != 3:
        viewer.dims.ndisplay = 3
    return layer


class DataCard(QGroupBox):
    """The raw stack, the angles it was taken at and which of them to use."""

    stack_changed = Signal()  # another stack is chosen, or none

    def __init__(self, viewer):
        super().__init__("Data")
        self.viewer = viewer
        form = QFormLayout(self)

        self._layer = None
        self.combo_layer = QComboBox()
        self.lbl_data = label("", "hint")
        self.chk_colours = QCheckBox()
        self.chk_colours.setChecked(True)
        self.chk_colours.setToolTip(
            "Reconstructs every colour of this scan, each into a layer of its own. "
            "Axis and wobble are found once for all, so the colours fit together.")
        self.combo_layer.currentIndexChanged.connect(self._update_data_info)
        self._refresh_layers()
        self.viewer.layers.events.inserted.connect(self._layer_added)
        self.viewer.layers.events.removed.connect(self._refresh_layers)
        row = QHBoxLayout()
        row.addWidget(self.combo_layer, 1)
        row.addWidget(button("Open...", self._open_file))
        form.addRow("Raw stack:", row)
        form.addRow(self.lbl_data)
        form.addRow(self.chk_colours)

        form.addRow("Recorded:", self._angle_row(
            "spin_angle_start", "spin_angle_stop",
            "Angles that all frames of the stack cover together. Scans of this "
            "plugin bring them along. For other files enter what was set in the "
            "scan, with all turns: two turns are 0 to 720. A wrong range puts every "
            "frame at a wrong angle."))
        form.addRow("Use:", self._angle_row(
            "spin_use_start", "spin_use_stop",
            "Only frames from the first up to the second angle are used, the others "
            "are left out. After several turns the angles count on: 0 to 360 is the "
            "first turn, 360 to 720 the second."))
        self.lbl_angles = label("", "hint")
        form.addRow(self.lbl_angles)
        self._typed = (0.0, 360.0)  # recorded, for stacks that do not say it
        self._scan = None
        for spin in (self.spin_angle_start, self.spin_angle_stop):
            spin.valueChanged.connect(self._recorded_typed)
        for spin in (self.spin_use_start, self.spin_use_stop):
            spin.valueChanged.connect(self._show_angles)
        self.stack_changed.connect(self._angles_of_the_stack)
        self._angles_of_the_stack()

    def _angle_row(self, first: str, last: str, tip: str) -> QHBoxLayout:
        """Two fields, kept under these names."""
        row = QHBoxLayout()
        for name, value in ((first, 0.0), (last, 360.0)):
            spin = QDoubleSpinBox()
            spin.setRange(-3600, 3600)
            spin.setValue(value)
            spin.setSuffix("°")
            spin.setKeyboardTracking(False)
            spin.setToolTip(tip)
            setattr(self, name, spin)
            if name == last:
                row.addWidget(QLabel("to"))
            row.addWidget(spin, 1)
        return row

    @staticmethod
    def _enter(spins, values):
        for spin, value in zip(spins, values):
            with QSignalBlocker(spin):  # not typed
                spin.setValue(value)

    def _angles_of_the_stack(self):
        """Another stack: what it says about itself, and all of it."""
        about = {} if self.layer is None else self.layer.metadata
        same, self._scan = self._scan, about.get("scan")
        if self._scan is not None and self._scan == same:
            return  # another colour, at the same angles
        self._known = None
        if "angle_step" in about:
            first = float(about.get("angle_start", 0.0))
            self._known = first, first + about["angle_step"] * self.layer.data.shape[0]
        self._enter((self.spin_angle_start, self.spin_angle_stop), self._known or self._typed)
        self._use_all()

    def _recorded_typed(self, *_):
        if self._known is None:
            self._typed = self.spin_angle_start.value(), self.spin_angle_stop.value()
        self._use_all()

    def _use_all(self):
        self._enter((self.spin_use_start, self.spin_use_stop), self._recorded())
        self._show_angles()

    def _recorded(self) -> tuple:
        """Unrounded if the fields show what the scan said."""
        typed = self.spin_angle_start.value(), self.spin_angle_stop.value()
        if self._known and all(abs(a - b) < 0.006 for a, b in zip(typed, self._known)):
            return self._known
        return typed

    def _used(self) -> tuple:
        """``(frames, first angle, last angle)`` to calculate with."""
        n = 0 if self.layer is None else self.layer.data.shape[0]
        return frames_between(n, *self._recorded(),
                              self.spin_use_start.value(), self.spin_use_stop.value())

    def angles(self) -> tuple:
        """Range that the frames in use cover, in degrees."""
        return self._used()[1:]

    @property
    def frames(self) -> slice:
        """The frames in use: of the chosen stack and the other colours of its scan."""
        return self._used()[0]

    def _show_angles(self, *_):
        """How many frames that is, and what several turns mean."""
        if self.layer is None:
            self.lbl_angles.setText("")
            return
        n = self.layer.data.shape[0]
        frames, first, last = self._used()
        used, span = frames.stop - frames.start, abs(last - first)
        text = f"Uses {'all ' if used == n else ''}{used}" + (f" of {n}" if used < n else "")
        text += f" frames, {first:.6g} to {last:.6g}°."
        if used < 2:
            text = status_text("warn", "No frames in this range.")
        elif span < 180 - max(1, span / used):
            text = status_text("warn", text, "Less than half a turn: part of the volume stays empty.")
        elif span > 361:
            text += (f" That is {span / 360:.3g} turns: views of the same angle are averaged. "
                     "If the sample moved in between, use one turn only.")
        if self._known is None and used >= 2:
            text += " The file does not say its angles: check <i>Recorded</i>."
        self.lbl_angles.setText(text)

    @property
    def layer(self) -> Optional[Image]:
        """The chosen layer."""
        name = self.combo_layer.currentText()
        return self.viewer.layers[name] if name and name in self.viewer.layers else None

    def _same_scan(self) -> list:
        """The chosen layer and the other colours of its scan."""
        chosen = self.layer
        scan = None if chosen is None else chosen.metadata.get("scan")
        if scan is None:
            return [] if chosen is None else [chosen]
        names = [self.combo_layer.itemText(i) for i in range(self.combo_layer.count())]
        # A stack that was scanned and also opened from its file counts once.
        found = {chosen.metadata.get("laser"): chosen}
        for name in names:
            layer = self.viewer.layers[name] if name in self.viewer.layers else None
            if layer is not None and layer.metadata.get("scan") == scan:
                found.setdefault(layer.metadata.get("laser"), layer)
        return sorted(found.values(), key=lambda la: str(la.metadata.get("laser")))

    def chosen(self) -> list:
        """The layers to reconstruct: one, or all colours of the scan."""
        layers = self._same_scan()
        return layers if self.chk_colours.isChecked() else [self.layer]

    @property
    def light_sheet(self) -> Optional[str]:
        """The light sheet a simulated scan was made with, None for others."""
        return None if self.layer is None else self.layer.metadata.get("light_sheet")

    @property
    def pixel_size(self) -> tuple:
        """Pixel size in um and objective the scan was made with, or Nones."""
        about = {} if self.layer is None else self.layer.metadata
        return about.get("pixel_um"), about.get("objective")

    def _layer_added(self, event):
        self._refresh_layers()
        if event.value.name.startswith(RAW_STACK):  # just scanned: it is meant
            self.combo_layer.setCurrentIndex(self.combo_layer.findText(event.value.name))

    def _refresh_layers(self, *_args):
        """List the stacks, but no volumes: they are results already."""
        current = self.combo_layer.currentText()
        self.combo_layer.blockSignals(True)  # the choice stays the same
        self.combo_layer.clear()
        for layer in self.viewer.layers:
            if (isinstance(layer, Image) and layer.data.ndim >= 3
                    and not layer.name.startswith(VOLUME)):
                self.combo_layer.addItem(layer.name)
        idx = self.combo_layer.findText(current)
        if idx >= 0:
            self.combo_layer.setCurrentIndex(idx)
        self.combo_layer.blockSignals(False)
        self._update_data_info()

    def _update_data_info(self, *_):
        """What the chosen layer holds, so a wrong one is noticed early."""
        layer = self.layer
        if layer is not None:
            shape = layer.data.shape
            self.lbl_data.setText(
                f"{shape[0]} frames of {' x '.join(str(n) for n in shape[1:])} px"
                + (f", {layer.metadata['laser']}" if layer.metadata.get("laser") else "")
                + (", simulated" if self.light_sheet else ""))
        else:
            self.lbl_data.setText("Open a raw stack or acquire one in the control panel.")
        colours = [str(la.metadata.get("laser")) for la in self._same_scan()]
        self.chk_colours.setVisible(len(colours) > 1)
        self.chk_colours.setText("All colours: " + ", ".join(colours))
        if layer is not self._layer:
            self._layer = layer
            self.stack_changed.emit()

    def stack(self) -> Optional[np.ndarray]:
        """The frames in use, or None after saying what is missing."""
        name = self.combo_layer.currentText()
        if not name:
            show_info("No input layer selected.")
            return None
        layer, frames = self.viewer.layers[name], self.frames
        if frames.stop - frames.start < 2:
            first, last = self._recorded()
            show_info(f"No frames between these angles. The scan covers {first:g} to {last:g}°.")
            return None
        data = np.asarray(layer.data[frames], dtype=np.float32)
        if data.ndim < 3:
            show_info("Input must be a 3D stack (angles, X, Y).")
            return None
        return data

    def _open_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open rotational light-sheet data",
            "",
            "All supported (*.tif *.tiff *.h5 *.hdf5 *.zarr);;"
            "TIFF (*.tif *.tiff);;"
            "HDF5 (*.h5 *.hdf5);;"
            "Zarr (*.zarr)",
        )
        if path:
            self.viewer.open(path, plugin="napari-lsft")
