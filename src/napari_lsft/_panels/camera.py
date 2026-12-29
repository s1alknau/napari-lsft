"""Camera: which one, its settings, live view."""

from __future__ import annotations

import threading
from typing import Optional

import numpy as np
from napari.utils.notifications import show_info
from qtpy.QtCore import QThread, Signal
from qtpy.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QSpinBox, QWidget,
)

from .._devices.camera import list_daheng_cameras, make_frame_source
from .style import button, set_role, status_text


class LiveWorker(QThread):
    """Frames from the camera, as fast as the viewer takes them."""

    frame = Signal(object)
    error = Signal(str)

    def __init__(self, source):
        super().__init__()
        self.source = source
        self._stop = False
        self._taken = threading.Event()

    def run(self):
        while not self._stop:
            try:
                img = np.asarray(self.source.get_frame())
            except Exception as e:  # noqa: BLE001
                if not self._stop:
                    self.error.emit(str(e))
                return
            self._taken.clear()
            self.frame.emit(img)
            # Not faster than shown (or frames pile up), and at most 30 fps.
            self.msleep(33)
            while not self._stop and not self._taken.wait(0.1):
                pass

    def taken(self):
        self._taken.set()

    def stop(self):
        self._stop = True
        self._taken.set()
        self.wait()


class CameraCard(QGroupBox):
    """Camera: which one, its settings, live view."""

    def __init__(self, panel):
        super().__init__("Camera")
        self.panel = panel
        self._live: Optional[LiveWorker] = None
        form = QFormLayout(self)

        self.combo_source = QComboBox()
        for text, kind in (("ImSwitch (single images)", "imswitch-http"),
                           ("ImSwitch (stream)", "imswitch-stream"),
                           ("Daheng camera (USB 3)", "gxipy"),
                           ("Simulated", "simulated")):
            self.combo_source.addItem(text, kind)
        form.addRow("Source:", self.combo_source)

        # ImSwitch: where it runs.
        self.edit_host = QLineEdit("127.0.0.1")
        self.spin_port = QSpinBox()
        self.spin_port.setRange(1, 65535)
        self.spin_port.setValue(8001)
        self._address = set_role(QWidget(), "plain")
        row = QHBoxLayout(self._address)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.edit_host, 3)
        row.addWidget(self.spin_port, 2)
        self._address.setToolTip("Address and port of ImSwitch.")
        lbl_address = QLabel("ImSwitch at:")
        form.addRow(lbl_address, self._address)

        self.combo_scene = QComboBox()
        self.combo_scene.addItem("Test scene to drive around in", True)
        self.combo_scene.addItem("Small phantom (fast scan)", False)
        self.combo_scene.setToolTip(
            "What the simulated camera sees. Test scene: 5 x 5 mm with a "
            "capillary and targets; move with the simulated drive under "
            "Stage and focus. Set before connecting.")
        lbl_scene = QLabel("Sample:")
        form.addRow(lbl_scene, self.combo_scene)

        # Daheng: which one, and its settings.
        self.combo_cam = QComboBox()
        self.combo_cam.setToolTip("Daheng cameras found on this computer.")
        self.btn_search = button("Search", self._search)
        self._pick = set_role(QWidget(), "plain")
        row = QHBoxLayout(self._pick)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.combo_cam, 1)
        row.addWidget(self.btn_search)
        lbl_pick = QLabel("Camera:")
        form.addRow(lbl_pick, self._pick)
        self.combo_binning = QComboBox()
        for n, text in ((1, "1 x 1 (full resolution)"), (2, "2 x 2"), (4, "4 x 4")):
            self.combo_binning.addItem(text, n)
        self.combo_binning.setCurrentIndex(2)
        self.combo_binning.setToolTip(
            "Averages neighbouring pixels in the camera: less noise and much "
            "less data. The reconstructed volume shrinks by 64 at 4 x 4. Set "
            "before connecting.")
        lbl_binning = QLabel("Binning:")
        form.addRow(lbl_binning, self.combo_binning)
        self.spin_exposure = QDoubleSpinBox()
        self.spin_exposure.setRange(0.01, 1000.0)
        self.spin_exposure.setDecimals(2)
        self.spin_exposure.setValue(50.0)
        self.spin_exposure.setSuffix(" ms")
        self.spin_exposure.setKeyboardTracking(False)
        self.spin_exposure.setToolTip(
            "Exposure of one image. A scan changes it to the nearest whole number "
            "of sweeps of the light sheet (at 200 Hz: multiples of 5 ms), "
            "otherwise a rolling-shutter camera shows bright and dark stripes.")
        self.spin_exposure.valueChanged.connect(self._settings_changed)
        lbl_exposure = QLabel("Exposure:")
        form.addRow(lbl_exposure, self.spin_exposure)
        self.spin_gain = QDoubleSpinBox()
        self.spin_gain.setRange(0.0, 24.0)
        self.spin_gain.setDecimals(1)
        self.spin_gain.setSuffix(" dB")
        self.spin_gain.setKeyboardTracking(False)
        self.spin_gain.setToolTip(
            "Amplification in the camera. Brightens the noise as well: raise "
            "exposure or laser power first.")
        self.spin_gain.valueChanged.connect(self._settings_changed)
        lbl_gain = QLabel("Gain:")
        form.addRow(lbl_gain, self.spin_gain)

        self.combo_trigger = QComboBox()
        self.combo_trigger.addItem("Software", "software")
        self.combo_trigger.addItem("Galvo (start of a sweep)", "galvo")
        self.combo_trigger.setToolTip(
            "What starts each image of a scan. Galvo: the galvo board sends a "
            "pulse at the start of a sweep, so every image gets the same "
            "light. Needs a cable from "
            "the board's Frame socket to camera pin 5 (Line2) and pin 2 "
            "(GND). The live view always uses Software.")
        lbl_trigger = QLabel("Trigger:")
        form.addRow(lbl_trigger, self.combo_trigger)

        row = QHBoxLayout()
        self.btn_connect = button("Connect", self.connect_camera)
        self.btn_disconnect = button("Disconnect", self.disconnect_camera)
        self.btn_live = button("Live")
        self.btn_live.setCheckable(True)
        self.btn_live.setToolTip(
            "Shows the camera image continuously. Does not switch any light.")
        self.btn_live.toggled.connect(self._live_toggled)
        for b in (self.btn_connect, self.btn_disconnect, self.btn_live):
            row.addWidget(b)
        form.addRow(row)
        self.lbl_state = QLabel(status_text("off", "Not connected"))
        self.lbl_state.setWordWrap(True)
        form.addRow(self.lbl_state)

        def show_fields(*_):
            kind = self.combo_source.currentData()
            for w in (lbl_address, self._address):
                w.setVisible(kind.startswith("imswitch"))
            for w in (lbl_scene, self.combo_scene):
                w.setVisible(kind == "simulated")
            for w in (lbl_pick, self._pick, lbl_binning, self.combo_binning,
                      lbl_exposure, self.spin_exposure, lbl_gain, self.spin_gain,
                      lbl_trigger, self.combo_trigger):
                w.setVisible(kind == "gxipy")
            if kind == "gxipy" and self.combo_cam.count() == 0:
                self._search()
        self.combo_source.currentIndexChanged.connect(show_fields)
        show_fields()
        self._show_connected(False)

    def _search(self):
        """List the Daheng cameras that are plugged in."""
        self.combo_cam.clear()
        try:
            found = list_daheng_cameras()
        except Exception as e:  # noqa: BLE001 - SDK missing or broken
            self.lbl_state.setText(status_text("warn", "Camera driver not usable", str(e)))
            return
        for cam in found:
            text = cam["model"] + ("" if cam["free"] else " - in use")
            self.combo_cam.addItem(f"{text} ({cam['sn']})", cam["sn"])
        if found:
            self.lbl_state.setText(status_text(
                "off", "Found, not connected",
                "" if any(c["free"] for c in found) else
                "In use by another program: close ImSwitch or Galaxy Viewer."))
        else:
            self.lbl_state.setText(status_text(
                "off", "No Daheng camera found",
                "Plug it into a USB 3 port, then press Search."))

    def _settings_changed(self, *_):
        """Exposure and gain take effect at once, also during live view."""
        src = self.panel.source
        if src is None or not hasattr(src, "set_exposure"):
            return
        try:
            us = src.set_exposure(self.spin_exposure.value() * 1000)
            db = src.set_gain(self.spin_gain.value())
        except Exception as e:  # noqa: BLE001
            show_info(f"Camera setting failed: {e}")
            return
        for spin, value in ((self.spin_exposure, us / 1000), (self.spin_gain, db)):
            spin.blockSignals(True)  # what the camera really took
            spin.setValue(value)
            spin.blockSignals(False)

    def show_exposure(self, ms: float):
        """Show an exposure the camera already has."""
        self.spin_exposure.blockSignals(True)
        self.spin_exposure.setValue(ms)
        self.spin_exposure.blockSignals(False)

    def restore_exposure(self):
        """Back to the value shown here, after a scan with its own ones."""
        self._settings_changed()

    def _show_connected(self, on: bool):
        self.btn_connect.setEnabled(not on)
        self.btn_disconnect.setEnabled(on)
        self.btn_live.setEnabled(on)
        for w in (self.combo_source, self._pick, self._address,
                  self.combo_scene, self.combo_binning):
            w.setEnabled(not on)
        self.panel.objective.refresh()

    def stop_live(self):
        if self._live is not None:
            self._live.stop()
            self._live = None
        self.btn_live.blockSignals(True)
        self.btn_live.setChecked(False)
        self.btn_live.blockSignals(False)
        self.btn_live.setText("Live")

    def _live_toggled(self, on: bool):
        if not on:
            self.stop_live()
            return
        if (self.panel.source is None or self.panel.stage.busy_with_camera
                or self.panel.scan.busy):
            self.stop_live()
            return
        self.btn_live.setText("Stop live")
        if "LSFT live" in self.panel.viewer.layers:  # a scan hides it
            self.panel.viewer.layers["LSFT live"].visible = True
        self._live = LiveWorker(self.panel.source)
        self._live.frame.connect(self._show_live)
        self._live.error.connect(self._live_failed)
        self._live.start()

    def _live_failed(self, msg: str):
        self.stop_live()
        show_info(f"Live view stopped: {msg}")

    def _show_live(self, frame):
        name = "LSFT live"
        if self._live is None:  # a last frame after "Stop live"
            return
        viewer = self.panel.viewer
        if name in viewer.layers and viewer.layers[name].data.shape == frame.shape:
            viewer.layers[name].data = frame
        else:
            if name in viewer.layers:
                viewer.layers.remove(name)
            viewer.dims.ndisplay = 2
            limits = getattr(self.panel.source, "display_range", None)
            viewer.add_image(frame, name=name, contrast_limits=limits)
        self._live.taken()

    def release(self):
        """Stop the live view and release the camera, without touching the UI."""
        if self._live is not None:
            self._live.stop()
            self._live = None
        if self.panel.source is not None:
            try:
                self.panel.source.close()
            except Exception:  # noqa: BLE001 - releasing must not raise
                pass

    def disconnect_camera(self):
        if self.panel.scan.busy:
            show_info("A scan is running - the camera stays connected.")
            return
        if self.panel.stage.busy:
            show_info("The stage is moving - press Stop first.")
            return
        self.stop_live()
        self.release()
        if self.panel.controller is self.panel.source and self.panel.source is not None:
            # The simulated rig was the rotation controller too.
            self.panel.lasers.all_off()
            self.panel.controller = None
            self.panel.boards.lbl_lsft.setText(status_text("off", "Not connected"))
            self.panel.enable_board_cards(False)
        self.panel.source = None
        self.lbl_state.setText(status_text("off", "Not connected"))
        self._show_connected(False)

    def connect_camera(self):
        kind = self.combo_source.currentData()
        kwargs = {}
        if kind.startswith("imswitch"):
            kwargs = dict(host=self.edit_host.text().strip(),
                          port=self.spin_port.value())
        elif kind == "gxipy":
            if self.combo_cam.count() == 0:
                self._search()
                if self.combo_cam.count() == 0:
                    return
            kwargs = dict(sn=self.combo_cam.currentData(),
                          exposure_us=self.spin_exposure.value() * 1000,
                          gain_db=self.spin_gain.value(),
                          binning=self.combo_binning.currentData())
        elif kind == "simulated":
            kwargs = dict(scene=self.combo_scene.currentData())
        try:
            self.panel.source = make_frame_source(kind, **kwargs).open()
        except Exception as e:  # noqa: BLE001
            self.panel.source = None
            self.lbl_state.setText(status_text("off", "Not connected"))
            show_info(f"Camera connect failed: {e}")
            return
        self._show_connected(True)
        detail = self.combo_source.currentText()
        if hasattr(self.panel.source, "describe"):
            detail = self.panel.source.describe()
        self.lbl_state.setText(status_text("ok", "Connected", detail))
        self.panel.stage.couple_simulation()

        if kind != "simulated":
            return
        if self.panel.controller is None:
            # No board: the simulated rig is its own rotation controller, so
            # the widget can be exercised with no hardware at all.
            self.panel.controller = self.panel.source
            self.panel.boards.lbl_lsft.setText(status_text("warn", "Simulated"))
            self.panel.enable_board_cards(True)
            self.lbl_state.setText(status_text(
                "warn", "Simulated", "rotation simulated too"))
        else:
            # Real board connected: keep it. The motor, lasers and light
            # sheet run for real; only the frames are simulated, following
            # the motor's angle (see _RotationMirror).
            self.lbl_state.setText(
                status_text("warn", "Simulated frames",
                            "motor, lasers and light sheet are real"))
