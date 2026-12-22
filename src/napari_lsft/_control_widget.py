"""
napari widget for LSFT hardware control + acquisition.

This is the "control in the plugin" front-end: it drives the UC2 ESP32 directly
(laser / LED / galvo / rotation) and pulls camera frames from a swappable
source (ImSwitch over HTTP/stream, or a Daheng camera via gxipy). ImSwitch, if
used, only needs to provide the camera (see acquisition/LSFT_camera.json).

The acquisition runs in a background thread and its result (raw stack, and
optionally the reconstructed 3D volume) is shown in the napari viewer.
"""

from __future__ import annotations

import threading
from typing import Optional

import numpy as np
import psutil
from napari.utils.notifications import show_info
from qtpy.QtCore import QThread, Signal
from qtpy.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ._acquire import acquire_stack
from ._devices.camera import list_daheng_cameras, make_frame_source
from ._devices.galvo import (DAC_CODE_MAX, DAC_CODE_MIN, DAC_FULL_CODE,
                     DAC_NEG_FULL_CODE, DAC_V_PER_CODE, DAC_ZERO_CODE,
                     GALVO_MAX_JUMP_CODES, GALVO_MAX_SLEW_CODES_PER_MS,
                     OPTICS_CLEAR_DEG_MECH, SHEET_MM_PER_DEG_MECH,
                     GalvoNotAvailable, GalvoScanner, code_to_mm,
                     SHEET_SHAPES, length_to_width, mm_to_code,
                     sheet_geometry, sheet_max_hz, sheet_uniform_fraction,
                     whole_sweeps)
from ._devices.lsft_board import ESP32Controller, ESP32NotAvailable
from ._reconstruction import display_limits, reconstruct_volume
from ._stage_panel import StagePanel
from ._style import (Collapsible, build_panel, button, finish_panel, form_widget,
                     label, set_role, status_text)
from ._tooltips import slow_tooltips

# The laser lines as wired on this rig: (nm, LASERid, colour). LASERid is the
# firmware channel (GPIO 16/17/18/19 for 1/2/3/4) -- the wiring order, not the
# spectral one, which is why 405 comes last. The colour is only for the on-air
# indicator: roughly what each wavelength looks like, not a calibrated value.
LASER_LINES = (
    (405, 4, "#8b5cf6"),   # violet
    (488, 1, "#22d3ee"),   # cyan-blue
    (532, 2, "#4ade80"),   # green
    (632, 3, "#f43f5e"),   # red
)

#: Indicator colour while a line is off.
_LED_OFF = "#3a3a3a"


def _led_style(colour: str, on: bool) -> str:
    """Stylesheet for the little round on-air lamp next to a laser line."""
    if on:
        return (f"background-color: {colour}; border-radius: 8px; "
                f"border: 1px solid {colour};")
    return f"background-color: {_LED_OFF}; border-radius: 8px; border: 1px solid #555;"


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

    def rotate(self, degrees, *args, **kwargs):
        out = self._real.rotate(degrees, *args, **kwargs)
        self._sim.rotate(degrees)
        return out

    def rotate_steps(self, steps, *args, **kwargs):
        out = self._real.rotate_steps(steps, *args, **kwargs)
        self._sim.rotate(steps * 360.0 / self._real.steps_per_turn)
        return out


# --------------------------------------------------------------------------- #
# Background acquisition worker
# --------------------------------------------------------------------------- #

class AcquisitionWorker(QThread):
    progress = Signal(int, int)
    finished = Signal(object)  # np.ndarray stack (or path str)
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


# --------------------------------------------------------------------------- #
# Main control widget
# --------------------------------------------------------------------------- #

class LSFTControlWidget(QWidget):
    """LSFT hardware control + acquisition for napari."""

    def __init__(self, napari_viewer):
        super().__init__()
        self.viewer = napari_viewer
        self.controller: Optional[ESP32Controller] = None
        self.galvo: Optional[GalvoScanner] = None
        self.source = None
        self._worker: Optional[AcquisitionWorker] = None
        self._live: Optional[LiveWorker] = None
        self._build_ui()
        app = QApplication.instance()
        if app is not None:  # a running thread must not outlive napari
            app.aboutToQuit.connect(self.stage_panel.shutdown)
            app.aboutToQuit.connect(self._close_camera)
        slow_tooltips(self)

    # ------------------------------------------------------------------ #
    # UI
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        content, layout, footer = build_panel(self)

        layout.addWidget(label("LSFT Control", "title"))
        layout.addWidget(label("Connect, set up the light, then scan", "hint"))
        layout.addWidget(self._boards_group())
        layout.addWidget(self._camera_group())
        layout.addWidget(self._illumination_group())
        layout.addWidget(self._sheet_group())
        layout.addWidget(self._rotation_group())
        self.stage_panel = StagePanel(self)
        layout.addWidget(Collapsible("Stage and focus", self.stage_panel))
        layout.addWidget(self._acquisition_group())
        layout.addStretch()

        # Always in reach, wherever the panel is scrolled to.
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        footer.addWidget(self.progress_bar)
        row = QHBoxLayout()
        row.addWidget(self.btn_acquire, 2)
        row.addWidget(self.btn_all_off, 1)
        footer.addLayout(row)
        self._set_hw_enabled(False)
        self.grp_sheet.setEnabled(False)
        finish_panel(content)

    # ---- Controller boards ----
    def _boards_group(self):
        """The two microcontrollers, together: they are what has to be live
        before anything else in this panel does something."""
        grp = QGroupBox("Controller boards")
        form = QFormLayout()
        grp.setLayout(form)

        # LSFT board: lasers + capillary rotation.
        # COM4, not "auto": UC2-REST's search opens every port in turn with
        # pyserial's defaults -- the galvo board's COM7 included, which resets
        # it and sends it foreign commands. "auto" still works if typed in.
        self.edit_port = QLineEdit("COM4")
        self.edit_port.setToolTip(
            "Port of the LSFT board (lasers, rotation): COM4 on this rig. "
            "'auto' searches all ports - including the galvo board's, which "
            "that resets; connect the galvo first if you use it.")
        self.edit_port.setMaximumWidth(70)
        row_esp = QHBoxLayout()
        row_esp.addWidget(self.edit_port)
        self.btn_connect_esp = QPushButton("Connect")
        self.btn_connect_esp.clicked.connect(self._connect_esp32)
        row_esp.addWidget(self.btn_connect_esp)
        # Disconnecting is not just tidiness: the port stays locked while the
        # widget holds it, so nothing else -- a bench script, a second napari
        # -- can reach the board until it is released.
        self.btn_disconnect_esp = QPushButton("Disconnect")
        self.btn_disconnect_esp.setEnabled(False)
        self.btn_disconnect_esp.clicked.connect(self._disconnect_esp32)
        row_esp.addWidget(self.btn_disconnect_esp)
        form.addRow("LSFT board:", row_esp)
        self.lbl_esp = QLabel(status_text("off", "Not connected"))
        self.lbl_esp.setWordWrap(True)
        form.addRow("", self.lbl_esp)

        # Galvo scanner: a second board on its own port. It has no usable
        # auto-detection -- it enumerates as a bare USB-Serial/JTAG device.
        self.edit_galvo_port = QLineEdit("COM7")
        self.edit_galvo_port.setMaximumWidth(70)
        self.edit_galvo_port.setToolTip("Port of the galvo board: COM7 on this rig.")
        row_galvo = QHBoxLayout()
        row_galvo.addWidget(self.edit_galvo_port)
        self.btn_connect_galvo = QPushButton("Connect")
        self.btn_connect_galvo.clicked.connect(self._connect_galvo)
        row_galvo.addWidget(self.btn_connect_galvo)
        # Releases COM7 for a bench script or a flash -- mirrors parked at
        # rest first, since the board keeps whatever it was last told.
        self.btn_disconnect_galvo = QPushButton("Disconnect")
        self.btn_disconnect_galvo.setEnabled(False)
        self.btn_disconnect_galvo.clicked.connect(self._disconnect_galvo)
        row_galvo.addWidget(self.btn_disconnect_galvo)
        form.addRow("Galvo board:", row_galvo)
        self.lbl_galvo = QLabel(status_text("off", "Not connected"))
        self.lbl_galvo.setWordWrap(True)
        form.addRow("", self.lbl_galvo)
        return grp

    # ---- Camera ----
    def _camera_group(self):
        grp = QGroupBox("Camera")
        form = QFormLayout()
        grp.setLayout(form)

        self.combo_source = QComboBox()
        for text, kind in (("ImSwitch (single images)", "imswitch-http"),
                           ("ImSwitch (stream)", "imswitch-stream"),
                           ("Daheng camera (USB 3)", "gxipy"),
                           ("Simulated", "simulated")):
            self.combo_source.addItem(text, kind)
        form.addRow("Source:", self.combo_source)

        # ImSwitch: where it runs.
        self.edit_cam_host = QLineEdit("127.0.0.1")
        self.spin_cam_port = QSpinBox()
        self.spin_cam_port.setRange(1, 65535)
        self.spin_cam_port.setValue(8001)
        self._cam_address = set_role(QWidget(), "plain")
        row = QHBoxLayout(self._cam_address)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.edit_cam_host, 3)
        row.addWidget(self.spin_cam_port, 2)
        self._cam_address.setToolTip("Address and port of ImSwitch.")
        lbl_address = QLabel("ImSwitch at:")
        form.addRow(lbl_address, self._cam_address)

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
        self.btn_cam_search = button("Search", self._search_cameras)
        self._cam_pick = set_role(QWidget(), "plain")
        row = QHBoxLayout(self._cam_pick)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.combo_cam, 1)
        row.addWidget(self.btn_cam_search)
        lbl_pick = QLabel("Camera:")
        form.addRow(lbl_pick, self._cam_pick)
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
            "Exposure of one image. Use a whole number of sweeps of the light "
            "sheet (at 200 Hz: multiples of 5 ms), otherwise a rolling-shutter "
            "camera shows bright and dark stripes.")
        self.spin_exposure.valueChanged.connect(self._camera_settings_changed)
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
        self.spin_gain.valueChanged.connect(self._camera_settings_changed)
        lbl_gain = QLabel("Gain:")
        form.addRow(lbl_gain, self.spin_gain)

        self.combo_trigger = QComboBox()
        self.combo_trigger.addItem("Software", "software")
        self.combo_trigger.addItem("Galvo (start of a sweep)", "galvo")
        self.combo_trigger.setToolTip(
            "What starts each image of a scan. Galvo: the galvo board sends a "
            "pulse at the start of a sweep, so every image gets the same "
            "light; the exposure is set to whole sweeps. Needs a cable from "
            "the board's Frame socket to camera pin 5 (Line2) and pin 2 "
            "(GND). The live view always uses Software.")
        lbl_trigger = QLabel("Trigger:")
        form.addRow(lbl_trigger, self.combo_trigger)

        row = QHBoxLayout()
        self.btn_connect_cam = button("Connect", self._connect_camera)
        self.btn_disconnect_cam = button("Disconnect", self._disconnect_camera)
        self.btn_live = button("Live")
        self.btn_live.setCheckable(True)
        self.btn_live.setToolTip(
            "Shows the camera image continuously. Does not switch any light.")
        self.btn_live.toggled.connect(self._live_toggled)
        for b in (self.btn_connect_cam, self.btn_disconnect_cam, self.btn_live):
            row.addWidget(b)
        form.addRow(row)
        self.lbl_cam = QLabel(status_text("off", "Not connected"))
        self.lbl_cam.setWordWrap(True)
        form.addRow(self.lbl_cam)

        def show_fields(*_):
            kind = self.combo_source.currentData()
            for w in (lbl_address, self._cam_address):
                w.setVisible(kind.startswith("imswitch"))
            for w in (lbl_scene, self.combo_scene):
                w.setVisible(kind == "simulated")
            for w in (lbl_pick, self._cam_pick, lbl_binning, self.combo_binning,
                      lbl_exposure, self.spin_exposure, lbl_gain, self.spin_gain,
                      lbl_trigger, self.combo_trigger):
                w.setVisible(kind == "gxipy")
            if kind == "gxipy" and self.combo_cam.count() == 0:
                self._search_cameras()
        self.combo_source.currentIndexChanged.connect(show_fields)
        show_fields()
        self._camera_connected(False)
        return grp

    # ---- Illumination ----
    def _illumination_group(self):
        """One row per wavelength: lamp, power, toggle.

        The four PWM channels are independent in firmware, so any combination
        can be on at once -- which the old single-selection dropdown hid. Each
        row therefore owns its own state, and the lamp shows it: with several
        lines lit, a label saying which one is "selected" would be a lie.
        """
        grp = QGroupBox("Illumination")
        outer = QVBoxLayout()
        grp.setLayout(outer)

        self._laser_rows = {}  # channel -> (lamp, spinbox, button)
        for nm, channel, colour in LASER_LINES:
            row = QHBoxLayout()

            lamp = QLabel()
            lamp.setFixedSize(16, 16)
            lamp.setStyleSheet(_led_style(colour, False))
            row.addWidget(lamp)

            label = QLabel(f"{nm} nm")
            label.setMinimumWidth(56)
            row.addWidget(label)

            spin = QSpinBox()
            spin.setRange(0, 255)
            spin.setValue(128)
            spin.setToolTip(f"PWM value 0-255 for LASERid {channel}")
            # Retune a running line without switching it off first.
            spin.valueChanged.connect(
                lambda v, c=channel: self._laser_power_changed(c, v))
            row.addWidget(spin)

            # The button says what a click will *do*; the lamp says what the
            # line is doing. A button reading "ON" next to a dark lamp is
            # unambiguous -- one reading "OFF" next to a dark lamp is not.
            btn = QPushButton("ON")
            btn.setCheckable(True)
            btn.setFixedWidth(56)
            btn.toggled.connect(lambda on, c=channel: self._laser_toggled(c, on))
            row.addWidget(btn)

            outer.addLayout(row)
            self._laser_rows[channel] = (lamp, spin, btn)

        # Sits in the footer (see _build_ui): in reach at any scroll position.
        self.btn_all_off = button("Lasers OFF", self._all_lasers_off, "danger")
        self.btn_all_off.setToolTip("Switches all four laser lines off.")
        return grp

    # ---- Light sheet ----
    def _sheet_group(self):
        """Light sheet and mirror aiming, in mm at the sample.

        Its own group because it is its own board: it follows the galvo
        connection, not the ESP32 one. Everything a user sets is in mm; the
        DAC codes behind it live in the collapsed "Advanced" part. The mm come
        from the driver's nominal scaling and the Stand 6 raytrace
        (``sheet_geometry()`` in _devices/galvo.py) -- good for orientation, not a
        calibration.
        """
        self.grp_sheet = QGroupBox("Light sheet (galvo)")
        grp = self.grp_sheet
        vbox = QVBoxLayout()
        grp.setLayout(vbox)
        self._sheet_running = False

        # Status first: is anything moving right now?
        self.lbl_sheet_state = QLabel()
        self.lbl_sheet_state.setWordWrap(True)
        vbox.addWidget(self.lbl_sheet_state)

        # ---- the sheet ----
        form = QFormLayout()
        vbox.addLayout(form)
        self.combo_sheet_axis = QComboBox()
        self.combo_sheet_axis.addItem("Horizontal - X mirror (lower)", "X")
        self.combo_sheet_axis.addItem("Vertical - Y mirror (upper)", "Y")
        self.combo_sheet_axis.setToolTip(
            "Which mirror sweeps. X (DAC A, lower mirror) spreads the sheet "
            "along Y, Y (DAC B, upper mirror) along Z. The other mirror "
            "holds still and sets where the sheet sits.")
        form.addRow("Direction:", self.combo_sheet_axis)

        self.combo_sheet_shape = QComboBox()
        self.combo_sheet_shape.addItem(
            "Rounded triangle (recommended)", SHEET_SHAPES["rounded"])
        self.combo_sheet_shape.addItem(
            "Triangle - most even", SHEET_SHAPES["triangle"])
        self.combo_sheet_shape.addItem(
            "Sine - gentlest, ends brighter", SHEET_SHAPES["sine"])
        self.combo_sheet_shape.setToolTip(
            "How the mirror moves. Triangle: constant speed, so the sheet is "
            "evenly lit, but it reverses sharply. Sine: smoothest for the "
            "scanner, but the beam lingers at the ends, which come out "
            "brighter. Rounded triangle: constant speed over most of the "
            "length, smooth reversals.")
        form.addRow("Sweep shape:", self.combo_sheet_shape)

        self.spin_sheet_hz = QDoubleSpinBox()
        self.spin_sheet_hz.setRange(1.0, 5000.0)
        self.spin_sheet_hz.setDecimals(0)
        self.spin_sheet_hz.setSingleStep(50)
        self.spin_sheet_hz.setSuffix(" Hz")
        self.spin_sheet_hz.setValue(200)
        self.spin_sheet_hz.setToolTip(
            "Sweeps per second. Aim for several sweeps per camera exposure. "
            "Capped by the scanner speed limit (about 1 V/ms): the longer the "
            "sheet and the rounder the shape, the lower the cap.")
        form.addRow("Sweep rate:", self.spin_sheet_hz)

        max_mm = code_to_mm(DAC_FULL_CODE, "X")  # +5 V, the window's edge
        self.spin_sheet_len = QDoubleSpinBox()
        self.spin_sheet_len.setRange(0.0, 2 * max_mm)
        self.spin_sheet_len.setDecimals(2)
        self.spin_sheet_len.setSingleStep(0.1)
        self.spin_sheet_len.setSuffix(" mm")
        self.spin_sheet_len.setValue(1.7)
        self.spin_sheet_len.setToolTip(
            "How long the sheet is in the sample. 1.7 mm is +/-1 degree "
            "of mirror rotation. The optics pass the beam without loss up "
            f"to about {self._clear_mm('X'):.1f} mm (horizontal) / "
            f"{self._clear_mm('Y'):.1f} mm (vertical).")
        form.addRow("Sheet length:", self.spin_sheet_len)
        # The two limits on length, for the chosen direction: what the optics
        # pass without loss, and what the driver's +/-5 V can reach at all.
        self.lbl_sheet_limits = QLabel()
        self.lbl_sheet_limits.setWordWrap(True)
        self.lbl_sheet_limits.setToolTip(
            "Loss-free: the focus lens (12.7 mm, f 25 mm) passes the beam "
            "without clipping up to +/-3 deg (horizontal) / +/-4 deg "
            "(vertical) of mirror rotation (Stand 6 raytrace). Maximum: the "
            "driver's +/-5 V input at its factory scaling, +/-20 deg optical. "
            "Both nominal, not measured here.")
        form.addRow(self.lbl_sheet_limits)

        self.spin_sheet_off = QDoubleSpinBox()
        self.spin_sheet_off.setRange(-max_mm, max_mm)
        self.spin_sheet_off.setDecimals(2)
        self.spin_sheet_off.setSingleStep(0.1)
        self.spin_sheet_off.setSuffix(" mm")
        self.spin_sheet_off.setToolTip(
            "Shifts the sheet along its own length. 0 = centred on the "
            "mirror's rest position.")
        form.addRow("Centre shift:", self.spin_sheet_off)

        self.spin_sheet_aim = QDoubleSpinBox()
        self.spin_sheet_aim.setRange(-max_mm, max_mm)
        self.spin_sheet_aim.setDecimals(2)
        self.spin_sheet_aim.setSingleStep(0.05)
        self.spin_sheet_aim.setSuffix(" mm")
        self.spin_sheet_aim.setToolTip(
            "Where the sheet sits across its length, set by the mirror that "
            "does not sweep. 0 = rest, the only position without holding "
            "current.")
        form.addRow("Sheet position:", self.spin_sheet_aim)

        self.lbl_sheet_geom = QLabel()
        self.lbl_sheet_geom.setWordWrap(True)
        self.lbl_sheet_geom.setToolTip(
            "Nominal: driver scaling +/-5 V = +/-10 deg mechanical (seller's "
            "figure, not measured here) and the Stand 6 raytrace, 0.87 / "
            "0.86 mm of sheet per mechanical degree.")
        form.addRow(self.lbl_sheet_geom)

        row = QHBoxLayout()
        self.btn_sheet_on = QPushButton("Light sheet ON")
        self.btn_sheet_on.clicked.connect(self._galvo_on)
        self.btn_sheet_off = QPushButton("OFF, to rest")
        self.btn_sheet_off.clicked.connect(self._galvo_off)
        row.addWidget(self.btn_sheet_on)
        row.addWidget(self.btn_sheet_off)
        vbox.addLayout(row)

        # ---- aiming the mirrors by hand ----
        w_aim, aim = form_widget()
        self.spin_aim_x = QDoubleSpinBox()
        self.spin_aim_y = QDoubleSpinBox()
        for spin, axis, label in ((self.spin_aim_x, "X", "Horizontal (X):"),
                                  (self.spin_aim_y, "Y", "Vertical (Y):")):
            lim = code_to_mm(DAC_FULL_CODE, axis)
            spin.setRange(-lim, lim)
            spin.setDecimals(2)
            spin.setSingleStep(0.1)
            spin.setSuffix(" mm")
            spin.setToolTip("Beam position in the sample, relative to the "
                            "mirror's rest position. Applied with 'Move'.")
            aim.addRow(label, spin)
        row = QHBoxLayout()
        b_move = QPushButton("Move")
        b_move.clicked.connect(self._galvo_aim)
        b_rest = QPushButton("Both to rest")
        b_rest.clicked.connect(self._galvo_rest)
        row.addWidget(b_move)
        row.addWidget(b_rest)
        aim.addRow(row)
        vbox.addWidget(Collapsible("Point the beam by hand", w_aim))

        # ---- advanced: what the board is actually sent ----
        w_adv, adv_form = form_widget()

        self.lbl_sheet_codes = QLabel()
        self.lbl_sheet_codes.setWordWrap(True)
        adv_form.addRow("Sent to board:", self.lbl_sheet_codes)

        # Raw codes, for measuring the transfer function with a meter.
        tip = (f"{DAC_ZERO_CODE} = 0 V (rest), {DAC_FULL_CODE} = +5 V, "
               f"{DAC_NEG_FULL_CODE} = -5 V. Measure + against - at a "
               f"driver's signal input, not against ground.")
        self.spin_hold_x = QSpinBox()
        self.spin_hold_y = QSpinBox()
        for spin, label in ((self.spin_hold_x, "Hold X (DAC A):"),
                            (self.spin_hold_y, "Hold Y (DAC B):")):
            spin.setRange(DAC_CODE_MIN, DAC_CODE_MAX)
            spin.setValue(DAC_ZERO_CODE)
            spin.setSingleStep(25)
            spin.setToolTip(tip)
            adv_form.addRow(label, spin)
        b_park = QPushButton("Hold these codes")
        b_park.clicked.connect(self._galvo_park)
        adv_form.addRow(b_park)
        vbox.addWidget(Collapsible("Advanced: DAC codes", w_adv))

        for w in (self.spin_sheet_len, self.spin_sheet_off,
                  self.spin_sheet_aim, self.spin_sheet_hz):
            w.valueChanged.connect(self._update_sheet_view)
        for w in (self.combo_sheet_axis, self.combo_sheet_shape):
            w.currentIndexChanged.connect(self._update_sheet_view)
        self._set_sheet_state("rest")
        self._update_sheet_view()
        return grp

    @staticmethod
    def _clear_mm(axis: str) -> float:
        """Sheet length the optics pass without loss on ``axis``."""
        return (2 * OPTICS_CLEAR_DEG_MECH[axis] * SHEET_MM_PER_DEG_MECH[axis])

    # ---- Rotation ----
    def _rotation_group(self):
        grp = QGroupBox("Rotation (A axis)")
        form = QFormLayout()
        grp.setLayout(form)

        self.spin_jog = QDoubleSpinBox()
        self.spin_jog.setRange(-360, 360); self.spin_jog.setValue(10)
        self.spin_jog.setSuffix("°")
        form.addRow("Step:", self.spin_jog)
        row = QHBoxLayout()
        b_minus = QPushButton("\u2212 Rotate"); b_minus.clicked.connect(lambda: self._rotate(-1))
        b_plus = QPushButton("Rotate +"); b_plus.clicked.connect(lambda: self._rotate(+1))
        row.addWidget(b_minus); row.addWidget(b_plus)
        form.addRow(row)
        row2 = QHBoxLayout()
        b_zero = QPushButton("Set zero"); b_zero.clicked.connect(self._zero)
        b_stop = set_role(QPushButton("Stop"), "danger"); b_stop.clicked.connect(self._stop)
        b_pos = QPushButton("Read pos"); b_pos.clicked.connect(self._read_pos)
        row2.addWidget(b_zero); row2.addWidget(b_stop); row2.addWidget(b_pos)
        form.addRow(row2)
        self.lbl_pos = QLabel("Position: -")
        form.addRow(self.lbl_pos)
        return grp

    # ---- Acquisition ----
    def _acquisition_group(self):
        grp = QGroupBox("Acquisition")
        form = QFormLayout()
        grp.setLayout(form)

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
        self.chk_transpose = QCheckBox("Capillary lies left to right in the image")
        self.chk_transpose.setToolTip(
            "The reconstruction expects the capillary upright in the image "
            "(top to bottom). Tick this if it lies across; the images are then "
            "turned while scanning.")
        form.addRow(self.chk_transpose)
        self.chk_auto_galvo = QCheckBox("Light sheet on during the scan")
        self.chk_auto_galvo.setChecked(True)
        form.addRow(self.chk_auto_galvo)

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

        # Sits in the footer (see _build_ui).
        self.btn_acquire = button("Start scan", self._start_acquire, "primary")
        return grp

    # ------------------------------------------------------------------ #
    # Connection handlers
    # ------------------------------------------------------------------ #
    def _connect_galvo(self):
        try:
            # connect() checks the firmware's DAC mapping and parks both
            # mirrors at rest; nothing sweeps until "Light sheet ON".
            self.galvo = GalvoScanner(
                port=self.edit_galvo_port.text().strip() or "COM7",
            ).connect()
        except GalvoNotAvailable as e:
            self.galvo = None
            self.lbl_galvo.setText(status_text("off", "Not connected"))
            show_info(str(e))
            return
        self.lbl_galvo.setText(status_text("ok", "Connected", self.galvo.identify()))
        self.grp_sheet.setEnabled(True)
        self._set_sheet_state("rest")
        self.btn_connect_galvo.setEnabled(False)
        self.btn_disconnect_galvo.setEnabled(True)

    def _disconnect_galvo(self):
        """Park both mirrors at rest, then release the port.

        The port now closes without resetting the board, so the board keeps
        whatever it was last told -- a running sheet would keep sweeping with
        nothing able to stop it but the 24 V. So the mirrors go to rest first.
        """
        if self.galvo is not None:
            try:
                if not self.galvo.light_sheet_off():
                    show_info("Galvo did not confirm 'mirrors to rest' - "
                              "check the scanners before leaving them.")
            except Exception:  # noqa: BLE001 - releasing the port must not raise
                show_info("Could not park the mirrors - check the scanners.")
            try:
                self.galvo.close()
            except Exception:  # noqa: BLE001
                pass
        self.galvo = None
        self._set_sheet_state("rest")
        self.lbl_galvo.setText(status_text("off", "Not connected"))
        self.grp_sheet.setEnabled(False)
        self.btn_connect_galvo.setEnabled(True)
        self.btn_disconnect_galvo.setEnabled(False)

    # ---- light sheet: settings <-> codes ----
    def _sheet_axis(self) -> str:
        return self.combo_sheet_axis.currentData()

    def _sheet_kwargs(self) -> dict:
        """The mm settings, converted to what GalvoScanner sends."""
        axis = self._sheet_axis()
        other = "Y" if axis == "X" else "X"
        return dict(
            center=mm_to_code(self.spin_sheet_off.value(), axis),
            width=length_to_width(self.spin_sheet_len.value(), axis),
            hz=self.spin_sheet_hz.value(),
            rounding=self.combo_sheet_shape.currentData(),
            park=mm_to_code(self.spin_sheet_aim.value(), other),
            axis=axis,
        )

    def _update_sheet_view(self, *_):
        """Refresh the readouts; mark settings changed while running."""
        axis = self._sheet_axis()
        clear_mm = self._clear_mm(axis)
        max_mm = 2 * code_to_mm(DAC_FULL_CODE, axis)
        self.spin_sheet_len.setMaximum(max_mm)
        self.lbl_sheet_limits.setText(
            f"<small>no loss at the lens up to <b>{clear_mm:.1f} mm</b> "
            f"(optics) &middot; longest possible <b>{max_mm:.1f} mm</b> "
            f"(driver &plusmn;5 V)</small>")
        kw = self._sheet_kwargs()
        g = sheet_geometry(kw["center"], kw["width"], axis)
        text = (f"= &plusmn;{g['half_deg_mech']:.1f}&deg; mirror rotation "
                f"(&plusmn;{g['half_volts']:.2f} V)")
        lo, hi = kw["center"] - kw["width"] // 2, kw["center"] + kw["width"] // 2
        if lo < DAC_CODE_MIN or hi > DAC_CODE_MAX:
            text += ("<br><font color='#d08000'>beyond the driver's +/-5 V "
                     "- the sweep is cut off at the limit</font>")
        elif not g["clear"]:
            text += ("<br><font color='#d08000'>longer than the optics pass "
                     "without loss - the sheet's ends are dimmed</font>")
        fmax = sheet_max_hz(kw["width"], kw["rounding"])
        hz = min(kw["hz"], fmax) if kw["width"] > 0 else 0.0
        even = sheet_uniform_fraction(kw["rounding"])
        text += f"<br>runs at <b>{hz:.0f} Hz</b>"
        if kw["hz"] > fmax and kw["width"] > 0:
            text += (f" <font color='#d08000'>(capped: {fmax:.0f} Hz is the "
                     f"most for this length and shape)</font>")
        else:
            text += f" (up to {fmax:.0f} Hz possible)"
        if even >= 0.995:
            text += "; evenly lit over the whole length"
        elif even <= 0.005:
            text += "; brightness rises towards the ends"
        else:
            text += (f"; evenly lit over the central "
                     f"{even * self.spin_sheet_len.value():.1f} mm "
                     f"({even * 100:.0f} %)")
        self.lbl_sheet_geom.setText(text)
        self.lbl_sheet_codes.setText(
            f"/sheet_act {axis}: centre {kw['center']}, width {kw['width']} "
            f"codes, {hz:.0f} Hz, round {kw['rounding']:.1f}; other axis "
            f"held at {kw['park']}.")
        if self._sheet_running:
            self.btn_sheet_on.setText("Apply changes")

    def _set_sheet_state(self, state: str):
        """Show what the mirrors are doing: 'rest', 'held', 'running'."""
        self._sheet_running = state == "running"
        self.btn_sheet_on.setText("Light sheet ON")
        if state == "running":
            what = self.combo_sheet_axis.currentText().split(" - ")[0].lower()
            text = (f"<span style='color:#16a34a'>&#9679;</span> "
                    f"<b>Light sheet running</b> - {what}, "
                    f"{self.spin_sheet_len.value():.2f} mm")
        elif state == "held":
            text = ("<span style='color:#d08000'>&#9679;</span> "
                    "<b>Mirrors held off rest</b> - holding current flows")
        else:
            text = ("<span style='color:#6b7280'>&#9679;</span> "
                    "<b>Mirrors at rest</b> (0 V)")
        if self.galvo is None:
            text = "<i>Connect the galvo board to use this section.</i>"
        self.lbl_sheet_state.setText(text)

    def _connect_esp32(self):
        try:
            # Steps per turn and the axis are properties of the rig, not
            # choices: the capillary always hangs on the A axis, and its
            # resolution is whatever one motor step is (see STEPS_PER_TURN).
            self.controller = ESP32Controller(
                serialport=self.edit_port.text().strip() or "COM4",
            ).connect()
        except ESP32NotAvailable as e:
            self.controller = None
            self.lbl_esp.setText(status_text("off", "Not connected"))
            show_info(str(e))
            return
        state = "Connected" if self.controller.is_connected else "Mock - no hardware"
        # Name the board that actually answered: with two ESP32s on the bench,
        # "connected" alone hides which one is listening.
        self.lbl_esp.setText(
            status_text("ok" if self.controller.is_connected else "warn",
                        state, self.controller.identify())
        )
        self._set_hw_enabled(True)
        self.btn_connect_esp.setEnabled(False)
        self.btn_disconnect_esp.setEnabled(True)

    def _disconnect_esp32(self):
        """Release the port -- every laser off first.

        Closing the port does not switch anything off: the firmware keeps its
        PWM channels exactly as they were, so a line left lit would stay lit
        with nothing able to command it. So the lasers go out first, and only
        then the port closes.
        """
        self._all_lasers_off()
        if self.stage_panel.uses_board(self.controller):
            self.stage_panel.disconnect_stage()  # its motors hang on this board
        if self.controller is not None:
            try:
                self.controller.close()
            except Exception:  # noqa: BLE001 - releasing the port must not raise
                pass
        self.controller = None
        self.lbl_esp.setText(status_text("off", "Not connected"))
        self._set_hw_enabled(False)
        self.btn_connect_esp.setEnabled(True)
        self.btn_disconnect_esp.setEnabled(False)

    def _search_cameras(self):
        """List the Daheng cameras that are plugged in."""
        self.combo_cam.clear()
        try:
            found = list_daheng_cameras()
        except Exception as e:  # noqa: BLE001 - SDK missing or broken
            self.lbl_cam.setText(status_text("warn", "Camera driver not usable", str(e)))
            return
        for cam in found:
            text = cam["model"] + ("" if cam["free"] else " - in use")
            self.combo_cam.addItem(f"{text} ({cam['sn']})", cam["sn"])
        if found:
            self.lbl_cam.setText(status_text(
                "off", "Found, not connected",
                "" if any(c["free"] for c in found) else
                "In use by another program: close ImSwitch or Galaxy Viewer."))
        else:
            self.lbl_cam.setText(status_text(
                "off", "No Daheng camera found",
                "Plug it into a USB 3 port, then press Search."))

    def _camera_settings_changed(self, *_):
        """Exposure and gain take effect at once, also during live view."""
        src = self.source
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

    def _camera_connected(self, on: bool):
        self.btn_connect_cam.setEnabled(not on)
        self.btn_disconnect_cam.setEnabled(on)
        self.btn_live.setEnabled(on)
        for w in (self.combo_source, self._cam_pick, self._cam_address,
                  self.combo_scene, self.combo_binning):
            w.setEnabled(not on)

    def _stop_live(self):
        if self._live is not None:
            self._live.stop()
            self._live = None
        self.btn_live.blockSignals(True)
        self.btn_live.setChecked(False)
        self.btn_live.blockSignals(False)
        self.btn_live.setText("Live")

    def _live_toggled(self, on: bool):
        if not on:
            self._stop_live()
            return
        if (self.source is None or self.stage_panel.busy_with_camera
                or (self._worker is not None and self._worker.isRunning())):
            self._stop_live()
            return
        self.btn_live.setText("Stop live")
        self._live = LiveWorker(self.source)
        self._live.frame.connect(self._show_live)
        self._live.error.connect(self._live_failed)
        self._live.start()

    def _live_failed(self, msg: str):
        self._stop_live()
        show_info(f"Live view stopped: {msg}")

    def _show_live(self, frame):
        name = "LSFT live"
        if self._live is None:  # a last frame after "Stop live"
            return
        if name in self.viewer.layers and self.viewer.layers[name].data.shape == frame.shape:
            self.viewer.layers[name].data = frame
        else:
            if name in self.viewer.layers:
                self.viewer.layers.remove(name)
            self.viewer.dims.ndisplay = 2
            limits = getattr(self.source, "display_range", None)
            self.viewer.add_image(frame, name=name, contrast_limits=limits)
        self._live.taken()

    def _close_camera(self):
        """Stop the live view and release the camera, without touching the UI."""
        if self._live is not None:
            self._live.stop()
            self._live = None
        if self.source is not None:
            try:
                self.source.close()
            except Exception:  # noqa: BLE001 - releasing must not raise
                pass

    def _disconnect_camera(self):
        if self._worker is not None and self._worker.isRunning():
            show_info("A scan is running - the camera stays connected.")
            return
        if self.stage_panel.busy:
            show_info("The stage is moving - press Stop first.")
            return
        self._stop_live()
        self._close_camera()
        if self.controller is self.source and self.source is not None:
            # The simulated rig was the rotation controller too.
            self._all_lasers_off()
            self.controller = None
            self.lbl_esp.setText(status_text("off", "Not connected"))
            self._set_hw_enabled(False)
        self.source = None
        self.lbl_cam.setText(status_text("off", "Not connected"))
        self._camera_connected(False)

    def _connect_camera(self):
        kind = self.combo_source.currentData()
        kwargs = {}
        if kind.startswith("imswitch"):
            kwargs = dict(host=self.edit_cam_host.text().strip(),
                          port=self.spin_cam_port.value())
        elif kind == "gxipy":
            if self.combo_cam.count() == 0:
                self._search_cameras()
                if self.combo_cam.count() == 0:
                    return
            kwargs = dict(sn=self.combo_cam.currentData(),
                          exposure_us=self.spin_exposure.value() * 1000,
                          gain_db=self.spin_gain.value(),
                          binning=self.combo_binning.currentData())
        elif kind == "simulated":
            kwargs = dict(scene=self.combo_scene.currentData())
        try:
            self.source = make_frame_source(kind, **kwargs).open()
        except Exception as e:  # noqa: BLE001
            self.source = None
            self.lbl_cam.setText(status_text("off", "Not connected"))
            show_info(f"Camera connect failed: {e}")
            return
        self._camera_connected(True)
        detail = self.combo_source.currentText()
        if hasattr(self.source, "describe"):
            detail = self.source.describe()
        self.lbl_cam.setText(status_text("ok", "Connected", detail))
        self.stage_panel.couple_simulation()

        if kind != "simulated":
            return
        if self.controller is None:
            # No board: the simulated rig is its own rotation controller, so
            # the widget can be exercised with no hardware at all.
            self.controller = self.source
            self.lbl_esp.setText(status_text("warn", "Simulated"))
            self._set_hw_enabled(True)
            self.lbl_cam.setText(status_text(
                "warn", "Simulated", "rotation simulated too"))
        else:
            # Real board connected: keep it. The motor, lasers and light
            # sheet run for real; only the frames are simulated, following
            # the motor's angle (see _RotationMirror).
            self.lbl_cam.setText(
                status_text("warn", "Simulated frames",
                            "motor, lasers and light sheet are real"))

    def _set_hw_enabled(self, enabled: bool):
        # illumination/rotation need the ESP32; acquisition needs both (checked at run)
        for grp in self.findChildren(QGroupBox):
            if grp.title() in ("Illumination", "Rotation (A axis)"):
                grp.setEnabled(enabled)

    # ------------------------------------------------------------------ #
    # Illumination handlers
    # ------------------------------------------------------------------ #
    def _guard(self):
        if self.controller is None:
            show_info("Connect the ESP32 first.")
            return False
        return True

    def _laser_lines_on(self) -> dict:
        """{LASERid: power} for every line currently switched on."""
        return {ch: spin.value()
                for ch, (_lamp, spin, btn) in self._laser_rows.items()
                if btn.isChecked()}

    def _set_lamp(self, channel: int, on: bool):
        lamp, _spin, btn = self._laser_rows[channel]
        colour = next(c for _nm, ch, c in LASER_LINES if ch == channel)
        lamp.setStyleSheet(_led_style(colour, on))
        btn.setText("OFF" if on else "ON")

    def _laser_toggled(self, channel: int, on: bool):
        if not self._guard():
            # Roll the button back rather than lighting a lamp for a laser
            # that was never commanded.
            _lamp, _spin, btn = self._laser_rows[channel]
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
            self._set_lamp(channel, False)
            return
        _lamp, spin, _btn = self._laser_rows[channel]
        if on:
            self.controller.laser_on(spin.value(), channel)
        else:
            self.controller.laser_off(channel)
        self._set_lamp(channel, on)

    def _laser_power_changed(self, channel: int, value: int):
        """Follow the slider live, but only for a line that is already on."""
        _lamp, _spin, btn = self._laser_rows[channel]
        if btn.isChecked() and self.controller is not None:
            self.controller.laser_on(value, channel)

    def _all_lasers_off(self):
        for channel, (_lamp, _spin, btn) in self._laser_rows.items():
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
            self._set_lamp(channel, False)
            if self.controller is not None:
                try:
                    self.controller.laser_off(channel)
                except Exception:  # noqa: BLE001
                    pass

    def _galvo_guard(self) -> bool:
        # The sheet is no longer on the ESP32: GALVO_ENABLED is off in the LSFT
        # firmware and its DAC pins now drive the rotation stepper, so there is
        # no fallback to offer here.
        if self.galvo is None:
            show_info("Connect the galvo board first (Galvo port).")
            return False
        return True

    def _galvo_on(self):
        if not self._galvo_guard():
            return
        self.galvo.set_sheet(**self._sheet_kwargs())
        if self.galvo.light_sheet_on():
            self._set_sheet_state("running")
            if self.galvo.sheet_hz is not None:
                self.lbl_sheet_state.setText(
                    self.lbl_sheet_state.text()
                    + f", {float(self.galvo.sheet_hz):.0f} Hz")
        else:
            show_info("Galvo did not acknowledge - is it still scanning a "
                      "long frame? Try again.")

    def _galvo_off(self):
        if self._galvo_guard() and self.galvo.light_sheet_off():
            self._set_sheet_state("rest")

    def _galvo_aim(self):
        """Hold the beam at the two mm positions."""
        if not self._galvo_guard():
            return
        x = mm_to_code(self.spin_aim_x.value(), "X")
        y = mm_to_code(self.spin_aim_y.value(), "Y")
        if self.galvo.park(x=x, y=y):
            at_rest = x == DAC_ZERO_CODE and y == DAC_ZERO_CODE
            self._set_sheet_state("rest" if at_rest else "held")
        else:
            show_info("Galvo did not acknowledge - try again.")

    def _galvo_rest(self):
        self.spin_aim_x.setValue(0.0)
        self.spin_aim_y.setValue(0.0)
        self._galvo_off()

    def _galvo_park(self):
        """Hold both mirrors at raw codes (Advanced) - for the meter."""
        if not self._galvo_guard():
            return
        x, y = self.spin_hold_x.value(), self.spin_hold_y.value()
        if self.galvo.park(x=x, y=y):
            at_rest = x == DAC_ZERO_CODE and y == DAC_ZERO_CODE
            self._set_sheet_state("rest" if at_rest else "held")
        else:
            show_info("Galvo did not acknowledge - try again.")

    # ------------------------------------------------------------------ #
    # Rotation handlers
    # ------------------------------------------------------------------ #
    def _rotate(self, sign):
        if self._guard():
            self.controller.rotate(sign * self.spin_jog.value(), blocking=False)

    def _zero(self):
        if self._guard():
            self.controller.zero_rotation()
            self.lbl_pos.setText("Position: 0.0°")

    def _stop(self):
        if self._guard():
            self.controller.stop(axis=self.controller.rotation_axis)

    def _read_pos(self):
        if self._guard():
            self.lbl_pos.setText(f"Position: {self.controller.rotation_position():.2f}°")

    # ------------------------------------------------------------------ #
    # Acquisition
    # ------------------------------------------------------------------ #
    def _browse_out(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save raw stack", "", "HDF5 (*.h5 *.hdf5);;Zarr (*.zarr)")
        if path:
            self.edit_out.setText(path)

    def _use_galvo_trigger(self) -> bool:
        """Let the galvo board trigger the camera; False (and why) if not."""
        if self.galvo is None:
            show_info("Trigger is set to Galvo, but no galvo board is connected.")
            return False
        if not self.galvo.can_trigger:
            show_info("The galvo firmware cannot trigger the camera yet. Flash "
                      "the current one, or set Trigger to Software.")
            return False
        if not (self.chk_auto_galvo.isChecked() or self._sheet_running):
            show_info("Trigger is set to Galvo, but the light sheet is off. "
                      "Tick 'Light sheet on during the scan' or switch it on.")
            return False
        sheet = self._sheet_kwargs()
        hz = round(min(sheet["hz"], sheet_max_hz(sheet["width"], sheet["rounding"])), 2)
        if hz <= 0:
            show_info("Trigger is set to Galvo, but the light sheet has no length.")
            return False
        try:
            exposure = whole_sweeps(self.spin_exposure.value() / 1000, hz)
            self.source.set_exposure(exposure * 1e6)
            self.source.use_trigger(self.galvo.trigger_frame)
        except Exception as e:  # noqa: BLE001
            show_info(f"Galvo trigger could not be set up: {e}")
            return False
        self.spin_exposure.blockSignals(True)
        self.spin_exposure.setValue(exposure * 1000)
        self.spin_exposure.blockSignals(False)
        return True

    def _start_acquire(self):
        if self.controller is None or self.source is None:
            show_info("Connect both the ESP32 and the camera first.")
            return
        if self._worker is not None and self._worker.isRunning():
            show_info("Acquisition already running.")
            return
        if self.stage_panel.busy:
            show_info("The stage is still moving.")
            return
        if not self._laser_lines_on():
            show_info("No laser line is on - the stack would be dark. "
                      "Switch at least one on in Illumination.")
            return
        if self.chk_auto_galvo.isChecked() and self.galvo is None:
            # Without a galvo board there is nothing to switch: falling back to
            # the ESP32 would call /dac_act, which its firmware only
            # acknowledges. Say so rather than record a stack in the dark.
            show_info("'Light sheet on during the scan' is ticked but no galvo board is connected "
                      "- the sheet will not be switched. Connect it, or untick "
                      "the box and drive the sweep yourself.")

        if self.galvo is not None:
            # The sweep the acquisition switches on is the one set here.
            self.galvo.set_sheet(**self._sheet_kwargs())

        params = dict(
            n_angles=self.spin_nangles.value(),
            angle_start=self.spin_astart.value(),
            angle_stop=self.spin_astop.value(),
            laser_lines=self._laser_lines_on(),
            auto_galvo=self.chk_auto_galvo.isChecked(),
            sheet=self.galvo,
            settle=self.spin_settle.value(),
            output=self.edit_out.text().strip() or None,
            transpose=self.chk_transpose.isChecked(),
        )
        self._stop_live()  # the scan needs the camera to itself
        self._galvo_triggered = (self.combo_source.currentData() == "gxipy"
                                 and self.combo_trigger.currentData() == "galvo")
        if self._galvo_triggered and not self._use_galvo_trigger():
            return
        self._reconstruct_after = self.chk_reconstruct.isChecked()
        self._acq_params = params

        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(params["n_angles"])
        self.progress_bar.setValue(0)
        self.btn_acquire.setEnabled(False)
        self.stage_panel.set_locked(True)

        controller = self.controller
        if (self.combo_source.currentData() == "simulated"
                and self.controller is not self.source):
            controller = _RotationMirror(self.controller, self.source)
        self._worker = AcquisitionWorker(controller, self.source, params)
        self._worker.progress.connect(lambda i, n: self.progress_bar.setValue(i))
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _after_acquisition(self):
        self.stage_panel.set_locked(False)
        # With auto light sheet the acquisition switched the sweep off again.
        if self._acq_params.get("auto_galvo") and self.galvo is not None:
            self._set_sheet_state("rest")
        if self._galvo_triggered and self.source is not None:
            try:
                self.source.use_trigger(None)  # live view needs no sheet
            except Exception as e:  # noqa: BLE001 - e.g. cable pulled
                show_info(f"Camera: {e}")

    def _on_finished(self, result):
        self.progress_bar.setVisible(False)
        self.btn_acquire.setEnabled(True)
        self._after_acquisition()

        if not isinstance(result, np.ndarray):
            show_info(f"Acquisition saved to {result}")
            return

        self.viewer.add_image(result, name="LSFT raw stack")

        # The volume has the image's width twice: a full-size image makes tens
        # of gigabytes, which would take napari down with it.
        need = 4.0 * result.shape[1] * result.shape[2] ** 2 + 8.0 * result.size
        free = psutil.virtual_memory().available
        if self._reconstruct_after and need > 0.8 * free:
            show_info(
                f"Raw stack {result.shape} acquired. Too large to reconstruct at "
                f"full size (about {need / 1e9:.0f} GB, {free / 1e9:.0f} GB free): use "
                "'Downsample' in the reconstruction panel, or more binning.")
        elif self._reconstruct_after:
            show_info("Reconstructing 3D volume...")
            info = {}
            volume = reconstruct_volume(
                result,
                angle_start=self._acq_params["angle_start"],
                angle_stop=self._acq_params["angle_stop"],
                auto_center=True,
                correct_wobble=True,
                info=info,
            )
            show_info(f"Axis {info.get('axis_offset_px', 0):+.2f} px, tilt "
                      f"{info.get('axis_tilt_px_per_row', 0):+.4f} px/row; "
                      f"{info.get('wobble', '')}"
                      + (f" - {info['axis_warning']}" if info.get("axis_warning") else ""))
            layer = self.viewer.add_image(
                volume, name="LSFT Reconstruction", rendering="mip",
                colormap="magma", contrast_limits=display_limits(volume))
            layer.contrast_limits_range = (0, 1)  # the slider's full travel
            if self.viewer.dims.ndisplay != 3:
                self.viewer.dims.ndisplay = 3
            show_info(f"Done: raw {result.shape} -> volume {volume.shape}")
        else:
            show_info(f"Acquired raw stack {result.shape}")

    def _on_error(self, msg):
        self.progress_bar.setVisible(False)
        self.btn_acquire.setEnabled(True)
        self._after_acquisition()
        show_info(f"Acquisition error: {msg}")
