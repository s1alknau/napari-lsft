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

from typing import Optional

import numpy as np
from napari.utils.notifications import show_info
from qtpy.QtCore import Qt, QThread, Signal
from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ._acquire import acquire_stack
from ._camera import make_frame_source
from ._galvo import (DAC_CODE_MAX, DAC_CODE_MIN, DAC_FULL_CODE,
                     DAC_MAX_WIDTH, DAC_NEG_FULL_CODE, DAC_SAFE_CENTER,
                     DAC_SAFE_WIDTH, DAC_V_PER_CODE, DAC_ZERO_CODE,
                     GALVO_MAX_JUMP_CODES,
                     GALVO_MAX_SLEW_CODES_PER_MS, GalvoNotAvailable,
                     OPTICS_CLEAR_DEG_MECH, min_dwell_us,
                     sheet_geometry, sweep_hz,
                     GalvoScanner, code_to_volts)
from ._hardware import ESP32Controller, ESP32NotAvailable
from ._reconstruction import reconstruct_volume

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
        self._build_ui()

    # ------------------------------------------------------------------ #
    # UI
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        # The panel is taller than most napari docks, so the whole stack lives
        # inside a scroll area; otherwise the lower groups are simply clipped.
        outer = QVBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        self.setLayout(outer)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # Let the dock get narrow without forcing a horizontal scrollbar.
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        outer.addWidget(scroll)

        content = QWidget()
        layout = QVBoxLayout()
        content.setLayout(layout)
        scroll.setWidget(content)

        title = QLabel("<b>LSFT Control &amp; Acquisition</b>")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)

        layout.addWidget(self._boards_group())
        layout.addWidget(self._camera_group())
        layout.addWidget(self._illumination_group())
        layout.addWidget(self._sheet_group())
        layout.addWidget(self._rotation_group())
        layout.addWidget(self._acquisition_group())

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)
        layout.addStretch()
        self._set_hw_enabled(False)
        self.grp_sheet.setEnabled(False)

    # ---- Controller boards ----
    def _boards_group(self):
        """The two microcontrollers, together: they are what has to be live
        before anything else in this panel does something."""
        grp = QGroupBox("Controller boards")
        form = QFormLayout()
        grp.setLayout(form)

        # LSFT board: lasers + capillary rotation.
        self.edit_port = QLineEdit("auto")
        form.addRow("ESP32 port:", self.edit_port)
        row_esp = QHBoxLayout()
        self.btn_connect_esp = QPushButton("Connect ESP32")
        self.btn_connect_esp.clicked.connect(self._connect_esp32)
        row_esp.addWidget(self.btn_connect_esp)
        # Disconnecting is not just tidiness: the port stays locked while the
        # widget holds it, so nothing else -- a bench script, a second napari
        # -- can reach the board until it is released.
        self.btn_disconnect_esp = QPushButton("Disconnect")
        self.btn_disconnect_esp.setEnabled(False)
        self.btn_disconnect_esp.clicked.connect(self._disconnect_esp32)
        row_esp.addWidget(self.btn_disconnect_esp)
        form.addRow(row_esp)
        self.lbl_esp = QLabel("<i>ESP32: not connected</i>")
        form.addRow(self.lbl_esp)

        # Galvo scanner: a second board on its own port. It has no usable
        # auto-detection -- it enumerates as a bare USB-Serial/JTAG device.
        self.edit_galvo_port = QLineEdit("COM7")
        form.addRow("Galvo port:", self.edit_galvo_port)
        self.btn_connect_galvo = QPushButton("Connect galvo")
        self.btn_connect_galvo.clicked.connect(self._connect_galvo)
        form.addRow(self.btn_connect_galvo)
        self.lbl_galvo = QLabel("<i>Galvo: not connected</i>")
        form.addRow(self.lbl_galvo)
        return grp

    # ---- Camera ----
    def _camera_group(self):
        grp = QGroupBox("Camera")
        form = QFormLayout()
        grp.setLayout(form)

        self.combo_source = QComboBox()
        self.combo_source.addItems(["imswitch-http", "imswitch-stream", "gxipy",
                                    "simulated"])
        form.addRow("Camera source:", self.combo_source)
        self.edit_cam_host = QLineEdit("127.0.0.1")
        form.addRow("ImSwitch host:", self.edit_cam_host)
        self.spin_cam_port = QSpinBox()
        self.spin_cam_port.setRange(1, 65535)
        self.spin_cam_port.setValue(8001)
        form.addRow("ImSwitch port:", self.spin_cam_port)
        self.btn_connect_cam = QPushButton("Connect camera")
        self.btn_connect_cam.clicked.connect(self._connect_camera)
        form.addRow(self.btn_connect_cam)
        self.lbl_cam = QLabel("<i>Camera: not connected</i>")
        form.addRow(self.lbl_cam)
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

        b_all_off = QPushButton("All lasers OFF")
        b_all_off.clicked.connect(self._all_lasers_off)
        outer.addWidget(b_all_off)
        return grp

    # ---- Light sheet ----
    def _sheet_group(self):
        """Its own group because it is its own board: the sheet follows the
        galvo connection, not the ESP32 one."""
        self.grp_sheet = QGroupBox("Light sheet")
        grp = self.grp_sheet
        form = QFormLayout()
        grp.setLayout(form)

        # Sweep geometry in DAC counts. Frequency and amplitude are gone:
        # they described the ESP32's own DAC waveform, and the sheet is now
        # formed by the UC2 galvo board instead.
        #
        # The defaults come from the transfer function in _galvo.py: the
        # output is bipolar, 0 V (rest) sits at DAC_ZERO_CODE, and voltage
        # falls as the code rises. Codes are limited to the +/-5 V window the
        # driver accepts.
        span = (f"{DAC_FULL_CODE} = {code_to_volts(DAC_FULL_CODE):+.1f} V, "
                f"{DAC_ZERO_CODE} = 0 V (mirror at rest), "
                f"{DAC_NEG_FULL_CODE} = "
                f"{code_to_volts(DAC_NEG_FULL_CODE):+.1f} V")
        self.spin_sheet_center = QSpinBox()
        self.spin_sheet_center.setRange(DAC_CODE_MIN, DAC_CODE_MAX)
        self.spin_sheet_center.setValue(DAC_SAFE_CENTER)
        self.spin_sheet_center.setToolTip(span)
        form.addRow(
            f"Sheet centre ({DAC_CODE_MIN}-{DAC_CODE_MAX}):",
            self.spin_sheet_center)
        self.spin_sheet_width = QSpinBox()
        self.spin_sheet_width.setRange(0, DAC_MAX_WIDTH)
        self.spin_sheet_width.setValue(DAC_SAFE_WIDTH)
        self.spin_sheet_width.setToolTip(
            "Full sweep in DAC codes (about 4 mV each; the 'Sheet' line "
            "below shows it as angle and mm). Starts at 1 V (+/-0.5 V "
            "about rest), a tenth of the full +/-5 V span. Widen it "
            "deliberately and watch the temperature -- full deflection "
            "is maximum coil current, held continuously.")
        form.addRow("Sheet width:", self.spin_sheet_width)
        # Step and dwell together set how fast the mirror moves. Both are
        # bounded by the speed limits in _galvo.py: the step can never exceed
        # GALVO_MAX_JUMP_CODES, and the dwell's minimum follows the step so
        # the sweep never exceeds GALVO_MAX_SLEW_CODES_PER_MS.
        self.spin_sheet_step = QSpinBox()
        self.spin_sheet_step.setRange(1, GALVO_MAX_JUMP_CODES)
        self.spin_sheet_step.setValue(8)
        self.spin_sheet_step.setToolTip(
            f"DAC codes per point, at most {GALVO_MAX_JUMP_CODES} "
            f"(about {GALVO_MAX_JUMP_CODES * abs(DAC_V_PER_CODE) * 1000:.0f} mV).")
        form.addRow("Sweep step:", self.spin_sheet_step)
        self.spin_sheet_dwell = QSpinBox()
        # 200 us with the default 1 V width is at most an 80 Hz triangle -- plenty
        # for a sheet, and gentle on the galvo.
        self.spin_sheet_dwell.setRange(min_dwell_us(8), 10000)
        self.spin_sheet_dwell.setValue(200)
        self.spin_sheet_dwell.setToolTip(
            "Time per point. Its minimum follows the step, so the mirror "
            f"never moves faster than about "
            f"{GALVO_MAX_SLEW_CODES_PER_MS * abs(DAC_V_PER_CODE):.1f} V/ms.")
        form.addRow("Dwell (us):", self.spin_sheet_dwell)
        self.lbl_sweep_hz = QLabel("")
        form.addRow("Sweep rate:", self.lbl_sweep_hz)
        self.spin_sheet_step.valueChanged.connect(self._update_sweep_limits)
        self.spin_sheet_dwell.valueChanged.connect(self._update_sweep_limits)
        self.spin_sheet_width.valueChanged.connect(self._update_sweep_limits)
        self._update_sweep_limits()
        # Two scanners, one per axis, each on its own DAC output. One sweeps
        # to form the sheet; the other holds a position, which is what aims
        # the sheet. So the parked position is a real control now, not a
        # placeholder for an output nothing is wired to.
        self.spin_sheet_park = QSpinBox()
        self.spin_sheet_park.setRange(DAC_CODE_MIN, DAC_CODE_MAX)
        self.spin_sheet_park.setValue(DAC_ZERO_CODE)
        self.spin_sheet_park.setToolTip(
            "Where the axis that is not sweeping is held -- this is what "
            "aims the sheet. 0 V is the mirror's rest position and the only "
            "one that costs no holding current.")
        form.addRow("Parked axis position:", self.spin_sheet_park)
        # Y is the firmware's fast axis ("BEWARE: Y is pixelclock"), so it is
        # the natural one to sweep. Which physical scanner hangs on which
        # output is not discoverable from the firmware -- swap the cables or
        # this setting, whichever is easier.
        self.combo_sheet_axis = QComboBox()
        self.combo_sheet_axis.addItem("Y  (DAC B)", "Y")
        self.combo_sheet_axis.addItem("X  (DAC A)", "X")
        self.combo_sheet_axis.setToolTip(
            "Which output sweeps to form the sheet. The other is held at "
            "the parked position above.")
        form.addRow("Sweep axis:", self.combo_sheet_axis)
        # The sweep in terms that mean something at the sample: mirror angle
        # and sheet length / position in mm. Nominal driver scaling and the
        # Stand 6 raytrace -- see sheet_geometry() in _galvo.py.
        self.lbl_sheet_geom = QLabel("")
        self.lbl_sheet_geom.setWordWrap(True)
        self.lbl_sheet_geom.setToolTip(
            "From the driver's nominal scaling (+/-5 V = +/-10 deg mechanical, "
            "not measured here) and the Stand 6 raytrace (0.87 / 0.86 mm of "
            "sheet travel per mechanical degree). Loss-free up to "
            f"+/-{OPTICS_CLEAR_DEG_MECH['X']:.0f} deg (X) and "
            f"+/-{OPTICS_CLEAR_DEG_MECH['Y']:.0f} deg (Y) mechanical; beyond "
            "that the focus lens clips the beam.")
        form.addRow("Sheet:", self.lbl_sheet_geom)
        self.spin_sheet_center.valueChanged.connect(self._update_sheet_geometry)
        self.spin_sheet_width.valueChanged.connect(self._update_sheet_geometry)
        self.combo_sheet_axis.currentIndexChanged.connect(
            self._update_sheet_geometry)
        self._update_sheet_geometry()
        row_g = QHBoxLayout()
        b_g_on = QPushButton("Light sheet ON"); b_g_on.clicked.connect(self._galvo_on)
        b_g_off = QPushButton("Light sheet OFF"); b_g_off.clicked.connect(self._galvo_off)
        row_g.addWidget(b_g_on); row_g.addWidget(b_g_off)
        form.addRow(row_g)

        # Hold both mirrors at fixed codes, no scan engine involved. Two
        # jobs: aligning the beam by hand, and the measurement that produced
        # the transfer function in _galvo.py -- step a code with a meter
        # across one driver's signal input and watch it walk from +5 V at
        # DAC_FULL_CODE through 0 V at DAC_ZERO_CODE to -5 V at
        # DAC_NEG_FULL_CODE.
        #
        # Setting the two axes to *different* codes is also how you find out
        # which physical scanner hangs on which output.
        tip = (f"{DAC_ZERO_CODE} = 0 V, mirror at rest. {DAC_FULL_CODE} and "
               f"{DAC_NEG_FULL_CODE} = +/-5 V, full deflection -- maximum "
               f"coil current, do not leave it there.")
        self.spin_hold_x = QSpinBox()
        self.spin_hold_x.setRange(DAC_CODE_MIN, DAC_CODE_MAX)
        self.spin_hold_x.setValue(DAC_ZERO_CODE)
        self.spin_hold_x.setSingleStep(100)
        self.spin_hold_x.setToolTip(tip)
        form.addRow("Hold X (DAC A):", self.spin_hold_x)
        self.spin_hold_y = QSpinBox()
        self.spin_hold_y.setRange(DAC_CODE_MIN, DAC_CODE_MAX)
        self.spin_hold_y.setValue(DAC_ZERO_CODE)
        self.spin_hold_y.setSingleStep(100)
        self.spin_hold_y.setToolTip(tip)
        form.addRow("Hold Y (DAC B):", self.spin_hold_y)
        b_park = QPushButton("Hold mirrors at these positions")
        b_park.clicked.connect(self._galvo_park)
        form.addRow(b_park)
        self.lbl_park = QLabel("")
        self.lbl_park.setWordWrap(True)
        form.addRow(self.lbl_park)
        return grp

    # ---- Rotation ----
    def _rotation_group(self):
        grp = QGroupBox("Rotation (A axis)")
        form = QFormLayout()
        grp.setLayout(form)

        self.spin_jog = QDoubleSpinBox()
        self.spin_jog.setRange(-360, 360); self.spin_jog.setValue(10)
        self.spin_jog.setSuffix(" deg")
        form.addRow("Jog step:", self.spin_jog)
        row = QHBoxLayout()
        b_minus = QPushButton("- Rotate"); b_minus.clicked.connect(lambda: self._rotate(-1))
        b_plus = QPushButton("Rotate +"); b_plus.clicked.connect(lambda: self._rotate(+1))
        row.addWidget(b_minus); row.addWidget(b_plus)
        form.addRow(row)
        row2 = QHBoxLayout()
        b_zero = QPushButton("Set zero"); b_zero.clicked.connect(self._zero)
        b_stop = QPushButton("Stop"); b_stop.clicked.connect(self._stop)
        b_pos = QPushButton("Read pos"); b_pos.clicked.connect(self._read_pos)
        row2.addWidget(b_zero); row2.addWidget(b_stop); row2.addWidget(b_pos)
        form.addRow(row2)
        self.lbl_pos = QLabel("position: -")
        form.addRow(self.lbl_pos)
        return grp

    # ---- Acquisition ----
    def _acquisition_group(self):
        grp = QGroupBox("Acquisition")
        form = QFormLayout()
        grp.setLayout(form)

        self.spin_nangles = QSpinBox()
        self.spin_nangles.setRange(2, 100000); self.spin_nangles.setValue(180)
        form.addRow("N angles:", self.spin_nangles)
        self.spin_astart = QDoubleSpinBox()
        self.spin_astart.setRange(-360, 360); self.spin_astart.setValue(0)
        form.addRow("Angle start:", self.spin_astart)
        self.spin_astop = QDoubleSpinBox()
        self.spin_astop.setRange(0, 720); self.spin_astop.setValue(180)
        form.addRow("Angle stop:", self.spin_astop)
        self.spin_settle = QDoubleSpinBox()
        self.spin_settle.setRange(0, 5); self.spin_settle.setValue(0.05)
        self.spin_settle.setSingleStep(0.01)
        form.addRow("Settle (s):", self.spin_settle)
        self.chk_auto_galvo = QCheckBox("Auto light sheet during scan")
        self.chk_auto_galvo.setChecked(True)
        form.addRow(self.chk_auto_galvo)

        row_out = QHBoxLayout()
        self.edit_out = QLineEdit("")
        self.edit_out.setPlaceholderText("raw stack .h5 / .zarr (optional)")
        b_browse = QPushButton("...")
        b_browse.clicked.connect(self._browse_out)
        row_out.addWidget(self.edit_out); row_out.addWidget(b_browse)
        form.addRow("Save raw to:", row_out)

        self.chk_reconstruct = QCheckBox("Reconstruct 3D volume after scan")
        self.chk_reconstruct.setChecked(True)
        form.addRow(self.chk_reconstruct)

        self.btn_acquire = QPushButton("▶  Acquire")
        self.btn_acquire.setStyleSheet("QPushButton { font-weight: bold; padding: 8px; }")
        self.btn_acquire.clicked.connect(self._start_acquire)
        form.addRow(self.btn_acquire)
        return grp

    # ------------------------------------------------------------------ #
    # Connection handlers
    # ------------------------------------------------------------------ #
    def _connect_galvo(self):
        try:
            self.galvo = GalvoScanner(
                port=self.edit_galvo_port.text().strip() or "COM7",
            ).connect()
        except GalvoNotAvailable as e:
            self.galvo = None
            self.lbl_galvo.setText("<i>Galvo: not connected</i>")
            show_info(str(e))
            return
        # connect() already applied the sweep, because opening the port reboots
        # the board and nothing it stores survives that.
        self._apply_sheet()
        self.lbl_galvo.setText(f"<b>Galvo:</b> {self.galvo.identify()}")
        self.grp_sheet.setEnabled(True)

    def _update_sweep_limits(self, *_):
        """Keep the dwell above the step's minimum and show the sweep rate."""
        step = self.spin_sheet_step.value()
        self.spin_sheet_dwell.setMinimum(min_dwell_us(step))
        hz = sweep_hz(self.spin_sheet_width.value(), step,
                      self.spin_sheet_dwell.value())
        # An upper bound: the firmware's own time per point comes on top.
        self.lbl_sweep_hz.setText(f"at most {hz:.0f} Hz (triangle)")

    def _update_sheet_geometry(self, *_):
        """Show the sweep as mirror angle and as sheet length in mm."""
        axis = self.combo_sheet_axis.currentData()
        g = sheet_geometry(self.spin_sheet_center.value(),
                           self.spin_sheet_width.value(), axis)
        where = "Y" if axis == "X" else "Z"
        text = (f"&plusmn;{g['half_volts']:.2f} V = "
                f"&plusmn;{g['half_deg_mech']:.1f}&deg; mech "
                f"(&plusmn;{g['half_deg_opt']:.1f}&deg; opt) &rarr; "
                f"<b>{g['length_mm']:.2f} mm</b> long in {where}")
        if abs(g["centre_mm"]) >= 0.005:
            text += f", centre {g['centre_mm']:+.2f} mm off rest"
        if not g["clear"]:
            text += (f"<br><font color='#d08000'>edge at "
                     f"{g['edge_deg_mech']:.1f}&deg; mech: beyond the "
                     f"loss-free range of the optics, the sheet edge is "
                     f"clipped</font>")
        self.lbl_sheet_geom.setText(text)

    def _sheet_kwargs(self) -> dict:
        return dict(
            center=self.spin_sheet_center.value(),
            width=self.spin_sheet_width.value(),
            step=self.spin_sheet_step.value(),
            dwell_us=self.spin_sheet_dwell.value(),
            park=self.spin_sheet_park.value(),
            axis=self.combo_sheet_axis.currentData(),
        )

    def _apply_sheet(self) -> bool:
        if self.galvo is None:
            return False
        return self.galvo.configure_sheet(**self._sheet_kwargs())

    def _connect_esp32(self):
        try:
            # Steps per turn and the axis are properties of the rig, not
            # choices: the capillary always hangs on the A axis, and its
            # resolution is whatever one motor step is (see STEPS_PER_TURN).
            self.controller = ESP32Controller(
                serialport=self.edit_port.text().strip() or "auto",
            ).connect()
        except ESP32NotAvailable as e:
            self.controller = None
            self.lbl_esp.setText("<i>ESP32: not connected</i>")
            show_info(str(e))
            return
        state = "connected" if self.controller.is_connected else "MOCK (no hardware)"
        # Name the board that actually answered: with two ESP32s on the bench,
        # "connected" alone hides which one is listening.
        self.lbl_esp.setText(
            f"<b>ESP32: {state}</b><br><small>{self.controller.identify()}</small>"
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
        if self.controller is not None:
            try:
                self.controller.close()
            except Exception:  # noqa: BLE001 - releasing the port must not raise
                pass
        self.controller = None
        self.lbl_esp.setText("<i>ESP32: not connected</i>")
        self._set_hw_enabled(False)
        self.btn_connect_esp.setEnabled(True)
        self.btn_disconnect_esp.setEnabled(False)

    def _connect_camera(self):
        kind = self.combo_source.currentText()
        kwargs = {}
        if kind.startswith("imswitch"):
            kwargs = dict(host=self.edit_cam_host.text().strip(),
                          port=self.spin_cam_port.value())
        try:
            self.source = make_frame_source(kind, **kwargs).open()
        except Exception as e:  # noqa: BLE001
            self.source = None
            self.lbl_cam.setText("<i>Camera: not connected</i>")
            show_info(f"Camera connect failed: {e}")
            return
        self.lbl_cam.setText(f"<b>Camera: {kind} connected</b>")

        # The simulated rig is its own rotation controller, so picking it also
        # satisfies the ESP32 half - no hardware needed to exercise the widget.
        if kind == "simulated":
            self.controller = self.source
            self.lbl_esp.setText("<b>ESP32: SIMULATED</b>")
            self._set_hw_enabled(True)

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
        if self._galvo_guard():
            self._apply_sheet()
            if not self.galvo.light_sheet_on():
                show_info("Galvo did not acknowledge - is it still scanning a "
                          "long frame? Try again.")

    def _galvo_off(self):
        if self._galvo_guard():
            self.galvo.light_sheet_off()

    def _galvo_park(self):
        """Hold both mirrors at the codes in the two spin boxes."""
        if not self._galvo_guard():
            return
        x, y = self.spin_hold_x.value(), self.spin_hold_y.value()
        if self.galvo.park(x=x, y=y):
            self.lbl_park.setText(
                f"<i>holding X={x} ({code_to_volts(x):+.2f} V) and "
                f"Y={y} ({code_to_volts(y):+.2f} V). Measure across + and "
                f"&minus; at a driver's signal input, not against "
                f"ground.</i>")
        else:
            self.lbl_park.setText("<i>no acknowledgement &mdash; try again</i>")

    # ------------------------------------------------------------------ #
    # Rotation handlers
    # ------------------------------------------------------------------ #
    def _rotate(self, sign):
        if self._guard():
            self.controller.rotate(sign * self.spin_jog.value(), blocking=False)

    def _zero(self):
        if self._guard():
            self.controller.zero_rotation()
            self.lbl_pos.setText("position: 0.0 deg")

    def _stop(self):
        if self._guard():
            self.controller.stop(axis=self.controller.rotation_axis)

    def _read_pos(self):
        if self._guard():
            self.lbl_pos.setText(f"position: {self.controller.rotation_position():.2f} deg")

    # ------------------------------------------------------------------ #
    # Acquisition
    # ------------------------------------------------------------------ #
    def _browse_out(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save raw stack", "", "HDF5 (*.h5 *.hdf5);;Zarr (*.zarr)")
        if path:
            self.edit_out.setText(path)

    def _start_acquire(self):
        if self.controller is None or self.source is None:
            show_info("Connect both the ESP32 and the camera first.")
            return
        if self._worker is not None and self._worker.isRunning():
            show_info("Acquisition already running.")
            return
        if not self._laser_lines_on():
            show_info("No laser line is on - the stack would be dark. "
                      "Switch at least one on in Illumination.")
            return
        if self.chk_auto_galvo.isChecked() and self.galvo is None:
            # Without a galvo board there is nothing to switch: falling back to
            # the ESP32 would call /dac_act, which its firmware only
            # acknowledges. Say so rather than record a stack in the dark.
            show_info("Auto light sheet is on but no galvo board is connected "
                      "- the sheet will not be switched. Connect it, or untick "
                      "the box and drive the sweep yourself.")

        params = dict(
            n_angles=self.spin_nangles.value(),
            angle_start=self.spin_astart.value(),
            angle_stop=self.spin_astop.value(),
            laser_lines=self._laser_lines_on(),
            auto_galvo=self.chk_auto_galvo.isChecked(),
            sheet=self.galvo,
            settle=self.spin_settle.value(),
            output=self.edit_out.text().strip() or None,
        )
        self._reconstruct_after = self.chk_reconstruct.isChecked()
        self._acq_params = params

        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(params["n_angles"])
        self.progress_bar.setValue(0)
        self.btn_acquire.setEnabled(False)

        self._worker = AcquisitionWorker(self.controller, self.source, params)
        self._worker.progress.connect(lambda i, n: self.progress_bar.setValue(i))
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_finished(self, result):
        self.progress_bar.setVisible(False)
        self.btn_acquire.setEnabled(True)

        if not isinstance(result, np.ndarray):
            show_info(f"Acquisition saved to {result}")
            return

        self.viewer.add_image(result, name="LSFT raw stack")

        if self._reconstruct_after:
            show_info("Reconstructing 3D volume...")
            volume = reconstruct_volume(
                result,
                angle_start=self._acq_params["angle_start"],
                angle_stop=self._acq_params["angle_stop"],
                auto_center=True,
            )
            self.viewer.add_image(volume, name="LSFT Reconstruction",
                                  rendering="mip", colormap="magma")
            if self.viewer.dims.ndisplay != 3:
                self.viewer.dims.ndisplay = 3
            show_info(f"Done: raw {result.shape} -> volume {volume.shape}")
        else:
            show_info(f"Acquired raw stack {result.shape}")

    def _on_error(self, msg):
        self.progress_bar.setVisible(False)
        self.btn_acquire.setEnabled(True)
        show_info(f"Acquisition error: {msg}")
