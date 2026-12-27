"""Which stack to reconstruct."""

from typing import Optional

import numpy as np
from napari.layers import Image
from napari.utils.notifications import show_info
from qtpy.QtCore import Signal
from qtpy.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel,
)

from .._reconstruction import display_limits
from .style import button, label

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
    """The raw stack and the angles it was taken at."""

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

        self.spin_angle_start = QDoubleSpinBox()
        self.spin_angle_start.setRange(-360, 360)
        self.spin_angle_start.setValue(0.0)
        self.spin_angle_start.setSuffix("°")

        self.spin_angle_stop = QDoubleSpinBox()
        self.spin_angle_stop.setRange(0, 720)
        self.spin_angle_stop.setValue(360.0)
        self.spin_angle_stop.setSuffix("°")
        row = QHBoxLayout()
        row.addWidget(self.spin_angle_start, 1)
        row.addWidget(QLabel("to"))
        row.addWidget(self.spin_angle_stop, 1)
        form.addRow("Angles:", row)

    def angles(self) -> tuple:
        """First and last angle of the scan, in degrees."""
        return self.spin_angle_start.value(), self.spin_angle_stop.value()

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
        """The chosen stack, or None after saying what is missing."""
        name = self.combo_layer.currentText()
        if not name:
            show_info("No input layer selected.")
            return None
        layer = self.viewer.layers[name]
        data = np.asarray(layer.data, dtype=np.float32)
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
