"""Scale bar and a video of the turning volume."""

from weakref import WeakKeyDictionary

import numpy as np
from napari.utils.notifications import show_info
from qtpy.QtCore import QSignalBlocker, QTimer
from qtpy.QtWidgets import (QCheckBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
                            QHBoxLayout, QSpinBox)

from .._video import VideoWriter, onto_axis, turned
from .recon_save import volume_layer
from .style import button, label

BAR_FONT = 14
UM = "um"
#: Axis of the volume: name, what it is.
AXES = (("X", "along the capillary"), ("Y", "across the capillary"),
        ("Z", "across the capillary, in depth"))


def _in_um(layer) -> bool:
    return any(str(unit) in ("um", "micrometer", "micron") for unit in layer.units)


class ShowCard(QGroupBox):
    """For talks. With the scale bar on, napari's coordinates are micrometers
    instead of voxels; off, everything is as it was."""

    def __init__(self, viewer):
        super().__init__("Scale bar and video")
        self.viewer = viewer
        self._layer = None                    # the volume the voxel size is about
        self._voxel = WeakKeyDictionary()     # volume layer: um, typed
        self._before = WeakKeyDictionary()    # layer: (scale, translate, units)
        self._factor = 1.0                    # um per world unit of before
        self._writer = None                   # while a video is made
        form = QFormLayout(self)

        self.chk_bar = QCheckBox("Scale bar")
        self.chk_bar.setToolTip("Shows a scale bar in the image, also in the video.")
        self.chk_bar.toggled.connect(self._bar_toggled)
        self.spin_voxel = QDoubleSpinBox()
        self.spin_voxel.setRange(0.0, 1000.0)
        self.spin_voxel.setDecimals(3)
        self.spin_voxel.setSuffix(" µm")
        self.spin_voxel.setSpecialValueText("unknown")
        self.spin_voxel.setKeyboardTracking(False)
        self.spin_voxel.setToolTip(
            "Edge length of a voxel. Filled in from the pixel size the volume was "
            "calculated with; the scale bar is only as right as this number.")
        self.spin_voxel.valueChanged.connect(self._voxel_typed)
        row = QHBoxLayout()
        row.addWidget(self.spin_voxel, 1)
        row.addWidget(self.chk_bar)
        form.addRow("Voxel size:", row)

        self.spin_seconds = QSpinBox()
        self.spin_seconds.setRange(2, 60)
        self.spin_seconds.setValue(10)
        self.spin_seconds.setSuffix(" s")
        self.spin_seconds.setToolTip("Time for one full turn. The video can be looped.")
        self.btn_video = button("Save video...", self.video)
        self.btn_video.setToolTip(
            "Full turns around the ticked axes, starting from the view as it is now: "
            "with these layers, colours, contrast and scale bar.")
        self.chk_axes = []
        row = QHBoxLayout()
        for name, what in AXES:
            box = QCheckBox(name)
            box.setToolTip(f"One full turn around {name}, {what}. With several axes "
                           "ticked, one turn after the other.")
            self.chk_axes.append(box)
            row.addWidget(box)
        self.chk_axes[0].setChecked(True)
        row.addStretch(1)
        form.addRow("Turn around:", row)
        row = QHBoxLayout()
        row.addWidget(self.spin_seconds, 1)
        row.addWidget(self.btn_video)
        form.addRow("One turn:", row)
        self.lbl_state = label("", "hint")
        form.addRow(self.lbl_state)
        self._say_hint()

        self._next = QTimer(self)
        self._next.setSingleShot(True)
        self._next.timeout.connect(self._frame)
        # Only once napari is done with adding or selecting the layer.
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self._follow_volume)
        for event in (viewer.layers.events.inserted, viewer.layers.events.removed,
                      viewer.layers.selection.events.active):
            event.connect(self._layers_changed)
        self._layers_changed()

    def _say_hint(self):
        self.lbl_state.setText("Turn and zoom the 3D view as the video should start.")

    # Scale bar -----------------------------------------------------------------

    def _layers_changed(self, _event=None):
        self._later.start(0)

    def _follow_volume(self):
        layer = volume_layer(self.viewer)
        if layer is not self._layer:
            self._layer = layer
            um = 0.0
            if layer is not None:
                um = self._voxel.get(layer) or layer.metadata.get("voxel_um") or 0.0
                if not um and layer not in self._before and _in_um(layer):
                    um = float(layer.scale[-1])  # a file that knows it
            with QSignalBlocker(self.spin_voxel):  # not typed
                self.spin_voxel.setValue(um)
        if self.chk_bar.isChecked():
            self._apply()

    def _voxel_typed(self, value):
        if self._layer is not None:
            self._voxel[self._layer] = value
        if not self.chk_bar.isChecked():
            return
        if value > 0:
            self._apply()
        else:
            self.chk_bar.setChecked(False)

    def _bar_toggled(self, on):
        if on:
            self._follow_volume()
            if self._layer is None or self.spin_voxel.value() <= 0:
                show_info("No reconstruction found. Run reconstruction first."
                          if self._layer is None else
                          "Type the voxel size first: without it there is no scale.")
                self.chk_bar.setChecked(False)
                return
            self._apply()
            bar = self.viewer.scale_bar
            bar.font_size = BAR_FONT
            if "unit" in getattr(type(bar), "model_fields", {}):  # before napari 0.9
                bar.unit = UM
        else:
            self._restore()
        self.viewer.scale_bar.visible = on

    def _apply(self):
        """Every layer in micrometers. All by the same factor, so that what lies
        on top of each other stays there."""
        factor = self.spin_voxel.value()
        if factor <= 0:  # another volume, of unknown size: no bar for it
            self.chk_bar.setChecked(False)
            return
        point = self.viewer.dims.point
        for layer in self.viewer.layers:
            if layer not in self._before:
                if _in_um(layer):  # a copy of one of ours, or it knows its size
                    continue
                self._before[layer] = (np.array(layer.scale), np.array(layer.translate),
                                       layer.units)
            scale, translate, _units = self._before[layer]
            layer.scale, layer.translate = scale * factor, translate * factor
            layer.units = (UM,) * layer.ndim
        self._keep_view(factor / self._factor, point)
        self._factor = factor

    def _restore(self):
        point = self.viewer.dims.point
        for layer in self.viewer.layers:
            if layer in self._before:
                layer.scale, layer.translate, layer.units = self._before[layer]
        self._before = WeakKeyDictionary()
        self._keep_view(1 / self._factor, point)
        self._factor = 1.0

    def _keep_view(self, factor, point):
        """The same picture and slice after all coordinates grew by ``factor``."""
        if factor == 1:
            return
        camera, dims = self.viewer.camera, self.viewer.dims
        camera.center = tuple(c * factor for c in camera.center)
        camera.zoom /= factor
        dims.point = tuple(p * factor for p in point)

    # Video ---------------------------------------------------------------------

    def video(self):
        if self._writer is not None:
            self._end("Video cancelled.", keep=False)
            return
        volume = volume_layer(self.viewer)
        if volume is None:
            show_info("No reconstruction found. Run reconstruction first.")
            return
        self._axes = [i for i, box in enumerate(self.chk_axes) if box.isChecked()]
        if not self._axes:
            show_info("Tick at least one axis to turn around.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save video", "", "MP4, for PowerPoint (*.mp4);;GIF (*.gif)")
        if not path:
            return
        try:
            self._writer = VideoWriter(path)
        except ImportError:
            show_info("MP4 needs the package 'av' (pip install av). Or save a GIF.")
            return
        except Exception as e:  # noqa: BLE001 - e.g. the file is open in PowerPoint
            show_info(f"Video: {e}")
            return
        self.viewer.dims.ndisplay = 3
        camera, bar = self.viewer.camera, self.viewer.scale_bar
        height, width = self.viewer.screenshot(canvas_only=True, flash=False).shape[:2]
        # As much as is seen now, in the video's size.
        grow = min(self._writer.size[0] / height, self._writer.size[1] / width)
        self._view = (camera.angles, camera.center, camera.zoom, bar.font_size)
        self._from = camera.view_direction, camera.up_direction
        low, high = volume.extent.world[:, -3:]
        middle = (low + high) / 2
        # napari's own middle is that of all layers, also of a longer raw stack.
        whole = np.max(high - low) * camera.zoom <= min(height, width)
        camera.center = (tuple(map(float, middle)) if whole or len(self._axes) > 1 else
                         onto_axis(camera.center, camera.view_direction, middle,
                                   self._axes[0]))
        camera.zoom *= grow
        bar.font_size *= grow
        self._n = 0
        self._turn = self.spin_seconds.value() * self._writer.fps  # pictures
        self._total = self._turn * len(self._axes)
        self.btn_video.setText("Cancel")
        self._next.start(0)

    def _frame(self):
        """One picture, then napari gets time for itself."""
        if self._writer is None:
            return
        try:
            turn, n = divmod(self._n, self._turn)
            self.viewer.camera.set_view_direction(
                *turned(*self._from, 360.0 * n / self._turn, self._axes[turn]))
            picture = self.viewer.screenshot(
                canvas_only=True, flash=False, size=self._writer.size)
            if self._writer is None:  # cancelled meanwhile
                return
            self._writer.add(picture)
            self._n += 1
            if self._n < self._total:
                self.lbl_state.setText(f"Picture {self._n} of {self._total}")
                self._next.start(10)  # so that Cancel gets its turn
                return
            path = self._writer.path
            self._writer.close()
            self._end(f"Saved {path}")
        except MemoryError:
            self._end("Video: not enough memory. Close other programs or remove layers "
                      "that are not needed.", keep=False)
        except Exception as e:  # noqa: BLE001 - e.g. disk full
            self._end(f"Video: {e}", keep=False)

    def _end(self, message, keep=True):
        writer, self._writer = self._writer, None
        self._next.stop()
        if not keep:
            writer.discard()
        camera, bar = self.viewer.camera, self.viewer.scale_bar
        camera.angles, camera.center, camera.zoom, bar.font_size = self._view
        self.btn_video.setText("Save video...")
        self._say_hint()
        show_info(message)
