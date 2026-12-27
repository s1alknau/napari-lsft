"""The volume as a 3D model that can be turned freely, e.g. in PowerPoint."""

from weakref import WeakKeyDictionary

import numpy as np
from napari.utils.notifications import show_info
from qtpy.QtCore import QSignalBlocker, Qt, QTimer
from qtpy.QtWidgets import (QApplication, QCheckBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                            QGroupBox, QHBoxLayout)

from .._model3d import save_model, surface_level
from .recon_save import volume_layer
from .style import button, label


class ModelCard(QGroupBox):
    """A model has only a surface: where the volume passes one brightness. It is
    filled in, can be looked at first and be changed."""

    def __init__(self, viewer):
        super().__init__("3D model")
        self.viewer = viewer
        self._layer = None
        self._level = WeakKeyDictionary()  # volume layer: found or typed
        self._shown = None                 # (layer, rendering, iso_threshold) before
        form = QFormLayout(self)
        self.spin_level = QDoubleSpinBox()
        self.spin_level.setRange(0.0, 1e6)
        self.spin_level.setDecimals(3)
        self.spin_level.setSingleStep(0.02)
        self.spin_level.setKeyboardTracking(False)
        self.spin_level.setToolTip(
            "The surface lies where the volume has this brightness. Lower: faint "
            "parts are included, and more noise. Higher: only the bright parts.")
        self.spin_level.valueChanged.connect(self._typed)
        self.chk_show = QCheckBox("Show surface")
        self.chk_show.setToolTip("Shows the volume the way the model will look, roughly.")
        self.chk_show.toggled.connect(self._show)
        row = QHBoxLayout()
        row.addWidget(self.spin_level, 1)
        row.addWidget(self.chk_show)
        form.addRow("Surface at:", row)
        self.btn_save = button("Save 3D model...", self.save)
        self.btn_save.setToolTip(
            "GLB file. In PowerPoint: Insert > 3D Models > This Device.")
        form.addRow(self.btn_save)
        form.addRow(label("Remove the capillary first, or it hides the sample.", "hint"))

        # Only once napari is done with adding or selecting the layer.
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self._follow_volume)
        for event in (viewer.layers.events.inserted, viewer.layers.events.removed,
                      viewer.layers.selection.events.active):
            event.connect(self._layers_changed)
        self._layers_changed()

    def _layers_changed(self, _event=None):
        self._later.start(0)

    def _follow_volume(self):
        layer = volume_layer(self.viewer)
        if layer is self._layer:
            return
        self.chk_show.setChecked(False)
        self._layer = layer
        if layer is not None and layer not in self._level:
            self._level[layer] = surface_level(layer.data, layer.contrast_limits)
        with QSignalBlocker(self.spin_level):  # not typed
            self.spin_level.setValue(0.0 if layer is None else self._level[layer])

    def _typed(self, value):
        if self._layer is not None:
            self._level[self._layer] = value
            if self._shown:
                self._layer.iso_threshold = value

    def _show(self, on):
        if on:
            self._follow_volume()
            layer = self._layer
            if layer is None:
                show_info("No reconstruction found. Run reconstruction first.")
                self.chk_show.setChecked(False)
                return
            self._shown = layer, layer.rendering, layer.iso_threshold
            self.viewer.dims.ndisplay = 3
            layer.iso_threshold = self.spin_level.value()
            layer.rendering = "iso"
        elif self._shown:
            layer, layer.rendering, layer.iso_threshold = self._shown
            self._shown = None

    def save(self):
        self._follow_volume()
        layer = self._layer
        if layer is None:
            show_info("No reconstruction found. Run reconstruction first.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save 3D model", "", "3D model, for PowerPoint (*.glb)")
        if not path:
            return
        if not path.lower().endswith(".glb"):
            path += ".glb"
        camera = self.viewer.camera
        colors = layer.colormap.map(np.linspace(0, 1, 256) ** layer.gamma)[:, :3]
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            n = save_model(path, layer.data, self.spin_level.value(), layer.contrast_limits,
                           colors, camera.view_direction, camera.up_direction, layer.scale)
            message = f"Saved {path} ({n:,} triangles)"
        except MemoryError:
            message = "3D model: not enough memory. Close other programs."
        except Exception as e:  # noqa: BLE001 - e.g. the file is open elsewhere
            message = f"3D model: {e}"
        finally:
            QApplication.restoreOverrideCursor()
        show_info(message)
