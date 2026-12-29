"""Which objective is in place, and the pixel size measured with it."""

from __future__ import annotations

import json
import re
from typing import Callable, Optional

import numpy as np
from napari.utils.notifications import show_info
from qtpy.QtCore import QSettings, Qt
from qtpy.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel,
)

from .._pixel_size import draw_lines, find_lines
from .style import FormWidget, button, label, status_text

IMAGE = "LSFT reference"
OVERLAY = "LSFT reference lines"


def magnification(name: str) -> Optional[float]:
    """10 for "10x" or "Plan 10x/0.3", None without a number in front of an x."""
    found = re.search(r"(\d+(?:[.,]\d+)?)\s*[x×]", name, re.IGNORECASE)
    return float(found.group(1).replace(",", ".")) if found else None


class ObjectiveCard(QGroupBox):
    """The objective, chosen by hand, and its pixel size.

    ``_known[objective][camera]`` holds a measurement: ``um`` per pixel without
    binning. Where the camera cannot tell its binning (ImSwitch), ``shape`` is
    the image size it was measured at: with another one, the pixel size may be
    another one too and is not used.
    """

    def __init__(self, panel):
        super().__init__("Objective")
        self.panel = panel
        self._measured: Optional[dict] = None
        self._hidden: list = []  # layers out of sight while measuring
        form = QFormLayout(self)

        self.combo = QComboBox()
        self.combo.setToolTip(
            "The objective in place. Choose it here after changing it: every "
            "scan takes its pixel size along to the reconstruction.")
        row = QHBoxLayout()
        row.addWidget(self.combo, 1)
        row.addWidget(button("Add...", self._add))
        row.addWidget(button("Remove", self._remove))
        form.addRow("In place:", row)
        self.lbl_pixel = QLabel()
        self.lbl_pixel.setWordWrap(True)
        form.addRow("Pixel size:", self.lbl_pixel)
        self.btn_open = button("Measure pixel size")
        self.btn_open.setCheckable(True)
        form.addRow(self.btn_open)

        self.tools = FormWidget()
        self.tools.form.setContentsMargins(0, 0, 0, 0)
        self.tools.form.addRow(label(
            "Bring a reference of known size into focus, for example a stage "
            "micrometer, then measure. Once per objective.", "hint"))
        self.combo_reference = QComboBox()
        self.combo_reference.addItem("Even lines or grid (automatic)", "lines")
        self.combo_reference.addItem("Any known length (draw a line)", "length")
        self.combo_reference.setToolTip(
            "Automatic: finds evenly spaced lines, also tilted ones: at least 5 "
            "that fill the image, or 10 in a part of it. "
            "Otherwise put the ends of a line on two points of known distance.")
        self.tools.form.addRow("Reference:", self.combo_reference)
        self.spin_um = QDoubleSpinBox()
        self.spin_um.setRange(0.1, 100000.0)
        self.spin_um.setDecimals(2)
        self.spin_um.setValue(10.0)
        self.spin_um.setSuffix(" µm")
        self.lbl_um = QLabel()
        self.tools.form.addRow(self.lbl_um, self.spin_um)
        self.btn_measure = button("Take image and measure", self.measure)
        self.tools.form.addRow(self.btn_measure)
        self.lbl_result = QLabel()
        self.lbl_result.setWordWrap(True)
        self.tools.form.addRow(self.lbl_result)
        self.btn_save = button("", self.save)
        self.tools.form.addRow(self.btn_save)
        form.addRow(self.tools)

        self._load()
        self.btn_open.toggled.connect(self.tools.setVisible)
        self.tools.setVisible(False)
        self.combo.currentIndexChanged.connect(self._objective_changed)
        self.combo_reference.currentIndexChanged.connect(self._reference_changed)
        self.spin_um.valueChanged.connect(self._show_result)
        self._reference_changed()
        self.refresh()

    # ---- remembered between sessions ----
    def _load(self):
        s = QSettings("napari-lsft", "objectives")
        try:
            self._known = dict(json.loads(s.value("known") or ""))
        except (TypeError, ValueError):
            self._known = {name: {} for name in ("4x", "10x", "20x")}
        self.combo.addItems(list(self._known))
        self.combo.setCurrentIndex(max(self.combo.findText(str(s.value("in place"))), 0))

    def _store(self):
        s = QSettings("napari-lsft", "objectives")
        s.setValue("known", json.dumps(self._known))
        s.setValue("in place", self.name)

    # ---- the list ----
    @property
    def name(self) -> str:
        return self.combo.currentText()

    def _add(self):
        name, ok = QInputDialog.getText(
            self, "Add an objective", "Name, with the magnification (e.g. 10x/0.3):")
        name = name.strip()
        if not ok or not name:
            return
        if name not in self._known:
            self._known[name] = {}
            self.combo.addItem(name)
        self.combo.setCurrentText(name)
        self._store()

    def _remove(self):
        if self.combo.count() < 2:
            show_info("One objective has to stay in the list.")
            return
        name = self.name
        if self._known[name]:
            from qtpy.QtWidgets import QMessageBox
            if QMessageBox.question(
                    self, "Remove an objective",
                    f"Remove {name} and its measured pixel size?") != QMessageBox.Yes:
                return
        del self._known[name]
        self.combo.removeItem(self.combo.currentIndex())
        self._store()

    def _objective_changed(self, *_):
        self._forget()  # it was measured with the other one
        self._store()
        self.refresh()

    # ---- the pixel size in use ----
    def _entry(self) -> Optional[dict]:
        if self.panel.source is None:
            return None
        return self._known.get(self.name, {}).get(self.panel.source.camera_id)

    @property
    def is_measured(self) -> bool:
        """Is there a value for this objective and the connected camera?"""
        return self._entry() is not None

    def for_scan(self) -> Callable:
        """What a scan started now should remember, as a function of the shape
        of its images (known only once the first one is there)."""
        entry, name = self._entry(), self.name
        binning = getattr(self.panel.source, "binning", None)

        def about(shape) -> dict:
            if entry is None:
                return {}
            if not binning and list(shape) != entry["shape"]:
                return {}
            return {"pixel_um": entry["um"] * (binning or 1), "objective": name}
        return about

    def refresh(self):
        """Show what holds for this objective and the connected camera."""
        source, entry = self.panel.source, self._entry()
        self.btn_measure.setEnabled(source is not None)
        self.btn_save.setText(f"Save for {self.name}")
        if source is None:
            known = self._known.get(self.name)
            self.lbl_pixel.setText(status_text(
                "off", "Measured" if known else "Not measured yet",
                "Connect the camera to see the value." if known else ""))
        elif entry is None:
            self.lbl_pixel.setText(status_text(
                "warn", "Not measured yet", "for this objective and camera"))
        else:
            binning = getattr(source, "binning", None)
            detail = f"measured {entry['date']}"
            if binning:
                detail += f", {binning} x {binning} binning"
            else:
                detail += (f", for images of {entry['shape'][1]} x {entry['shape'][0]} px: "
                           "measure again after changing the binning")
            self.lbl_pixel.setText(status_text(
                "ok", f"{entry['um'] * (binning or 1):.4g} µm", detail))

    # ---- measuring ----
    def _reference_changed(self, *_):
        lines = self.combo_reference.currentData() == "lines"
        self.lbl_um.setText("Line spacing:" if lines else "Length:")
        self.spin_um.setToolTip(
            "Real distance from one line to the next (stage micrometer: often "
            "10 µm)." if lines else "Real distance between the ends of the line.")
        self.btn_measure.setText("Take image and measure" if lines else
                                 "Take image and draw a line")
        self._forget()

    def _forget(self):
        self._measured = None
        self._show_result()

    def measure(self):
        source = self.panel.source
        if source is None:
            show_info("Connect the camera first.")
            return
        if self.panel.scan.busy or self.panel.stage.busy:
            show_info("Wait until the scan or the stage has finished.")
            return
        self.panel.camera.stop_live()
        self._forget()
        try:
            image = np.asarray(source.get_frame())
        except Exception as e:  # noqa: BLE001
            show_info(f"No image from the camera: {e}")
            return
        if image.ndim != 2:
            show_info("The camera must deliver black and white images.")
            return
        viewer = self.panel.viewer
        self._clear_viewer()
        viewer.dims.ndisplay = 2
        self._hidden = [layer for layer in viewer.layers if layer.visible]
        for layer in self._hidden:
            layer.visible = False  # otherwise they shine through or cover it
        viewer.add_image(image, name=IMAGE)
        self._taken = dict(camera=source.camera_id, shape=list(image.shape),
                           binning=getattr(source, "binning", None), name=self.name)
        width = max(image.shape) / 400
        if self.combo_reference.currentData() == "lines":
            # A few seconds when the lines fill only a part of a large image.
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                lines = find_lines(image)
            finally:
                QApplication.restoreOverrideCursor()
            if lines is None:
                self.lbl_result.setText(status_text(
                    "warn", "No evenly spaced lines found",
                    "Check focus and light; at least 10 lines should be in the image. "
                    "Or choose 'Any known length' and draw a line."))
                return
            drawn = draw_lines(lines, image.shape)
            viewer.add_shapes(drawn, shape_type="line", edge_width=width / 2,
                              edge_color="#22d3ee", opacity=0.6, name=OVERLAY)
            self._measured = dict(self._taken, px=lines.spacing, lines=len(drawn))
        else:
            h, w = image.shape
            layer = viewer.add_shapes(
                [np.array([[h / 2, w * 0.25], [h / 2, w * 0.75]])], shape_type="line",
                edge_width=width, edge_color="#22d3ee", name=OVERLAY)
            layer.mode = "direct"
            layer.events.data.connect(lambda *_: self._line_moved(layer))
            self._line_moved(layer)
        self._show_result()

    def _clear_viewer(self):
        """Take the reference away and show again what it had hidden."""
        layers = self.panel.viewer.layers
        for name in (OVERLAY, IMAGE):
            if name in layers:
                layers.remove(name)
        for layer in self._hidden:
            layer.visible = True
        self._hidden = []

    def _line_moved(self, layer):
        if self.combo_reference.currentData() != "length" or self._taken["name"] != self.name:
            return
        length = 0.0
        if len(layer.data):
            ends = np.asarray(layer.data[-1])
            length = float(np.linalg.norm(ends[-1] - ends[0]))
        self._measured = dict(self._taken, px=length) if length > 1 else None
        self._show_result()

    def _um(self) -> float:
        """Measured micrometres per pixel of the image."""
        return self.spin_um.value() / self._measured["px"]

    def _show_result(self, *_):
        found = self._measured
        self.btn_save.setEnabled(found is not None)
        if found is None:
            self.lbl_result.setText("")
            return
        if "lines" in found:
            check = ("Check: a blue line must lie on every line of the reference, "
                     "with none left out.")
            what = f"{found['px']:.2f} px between two lines"
        else:
            check = "Drag the ends of the blue line onto the reference."
            what = f"{found['px']:.1f} px long"
        text = status_text("ok", f"{self._um():.4g} µm per pixel ({what})", check)
        doubt = self._doubt()
        self.lbl_result.setText(text + (
            "<br>" + status_text("warn", "Does not fit", doubt) if doubt else ""))

    def _doubt(self) -> str:
        """Compare with another objective: pixel size times magnification is
        the same for all of them, as long as tube and camera stay."""
        mine = magnification(self.name)
        if not mine:
            return ""
        um = self._um()
        for name, cameras in self._known.items():
            other, entry = magnification(name), cameras.get(self._measured["camera"])
            if name == self.name or not other or entry is None:
                continue
            if not self._measured["binning"] and entry["shape"] != self._measured["shape"]:
                continue
            expected = entry["um"] * other / mine * (self._measured["binning"] or 1)
            if abs(um / expected - 1) > 0.1:
                return (f"From {name}, about {expected:.3g} µm is expected. Check the "
                        "spacing typed above and the objective chosen.")
        return ""

    def save(self):
        found = self._measured
        if found is None:
            return
        from datetime import date
        um = self._um()
        self._known[self.name][found["camera"]] = {
            "um": um / (found["binning"] or 1), "shape": found["shape"],
            "date": date.today().isoformat()}
        self._store()
        self.refresh()
        self.btn_open.setChecked(False)
        self._clear_viewer()
        self._forget()
        show_info(f"Pixel size for {self.name} saved: {um:.4g} µm. New scans use it.")
