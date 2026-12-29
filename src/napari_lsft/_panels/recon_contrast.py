"""Contrast of the reconstructed volume: set by itself, changed as numbers."""

import numpy as np
from napari.utils.notifications import show_info
from qtpy.QtCore import QSignalBlocker, QTimer
from qtpy.QtWidgets import QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel

from .._reconstruction import display_limits
from .recon_save import volume_layer
from .style import button, label

SMALLEST = 0.001  # between black and white


class ContrastCard(QGroupBox):
    """Black and white of the chosen volume, always the same as napari's own
    slider. A new volume comes with fitting values already."""

    def __init__(self, viewer):
        super().__init__("Contrast")
        self.viewer = viewer
        self._layer = None
        form = QFormLayout(self)
        self.spin_black = self._spin(
            "Everything up to this is shown black. Higher: less noise and "
            "less of the capillary.")
        self.spin_white = self._spin(
            "Everything from this on is shown at full brightness. Lower: "
            "faint parts are easier to see, bright ones are overexposed.")
        self.spin_black.valueChanged.connect(lambda v: self._typed(
            v, max(self.spin_white.value(), v + SMALLEST)))
        self.spin_white.valueChanged.connect(lambda v: self._typed(
            min(self.spin_black.value(), v - SMALLEST), v))
        self.btn_auto = button("Auto", self.auto)
        self.btn_auto.setToolTip("Back to the values that fit this volume.")
        row = QHBoxLayout()
        row.addWidget(self.spin_black, 1)
        row.addWidget(QLabel("to"))
        row.addWidget(self.spin_white, 1)
        row.addWidget(self.btn_auto)
        form.addRow("Black / white:", row)
        self.lbl_layer = label("", "hint")
        form.addRow(self.lbl_layer)

        # Only once napari is done with adding or selecting the layer.
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self._follow_volume)
        for event in (viewer.layers.events.inserted, viewer.layers.events.removed,
                      viewer.layers.selection.events.active):
            event.connect(self._layers_changed)
        self._show_limits()
        self._layers_changed()

    @staticmethod
    def _spin(tip):
        spin = QDoubleSpinBox()
        spin.setRange(0.0, 1e6)
        spin.setDecimals(3)
        spin.setSingleStep(0.01)
        spin.setKeyboardTracking(False)  # a number half typed does not count
        spin.setToolTip(tip + " Changes only the display, not the data.")
        return spin

    def _layers_changed(self, _event=None):
        self._later.start(0)

    def _follow_volume(self):
        layer = volume_layer(self.viewer)
        if layer is not self._layer:
            if self._layer is not None:
                self._layer.events.contrast_limits.disconnect(self._show_limits)
            self._layer = layer
            if layer is not None:
                layer.events.contrast_limits.connect(self._show_limits)
        self._show_limits()

    def _show_limits(self, _event=None):
        """Also when napari's slider was moved."""
        limits = (0.0, 1.0) if self._layer is None else self._layer.contrast_limits
        for spin, value in zip((self.spin_black, self.spin_white), limits):
            with QSignalBlocker(spin):
                spin.setValue(value)
        self.lbl_layer.setText("Set as soon as there is a volume." if self._layer is None
                               else f"{self._layer.name}. Only the display changes.")

    def _typed(self, black, white):
        if self._layer is not None:
            black = max(0.0, black)
            self._layer.contrast_limits = (black, max(white, black + SMALLEST))

    def auto(self):
        self._follow_volume()
        if self._layer is None:
            show_info("No reconstruction found. Run reconstruction first.")
            return
        self._layer.contrast_limits = display_limits(np.asarray(self._layer.data))
