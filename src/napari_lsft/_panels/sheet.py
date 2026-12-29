"""Light sheet and mirror aiming."""

from __future__ import annotations

from napari.utils.notifications import show_info
from qtpy.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QPushButton, QSpinBox, QVBoxLayout,
)

from .._devices.galvo import (
    code_to_mm, DAC_CODE_MAX, DAC_CODE_MIN, DAC_FULL_CODE, DAC_NEG_FULL_CODE,
    DAC_ZERO_CODE, length_to_width, mm_to_code, OPTICS_CLEAR_DEG_MECH,
    sheet_geometry, sheet_max_hz, SHEET_MM_PER_DEG_MECH, SHEET_SHAPES,
    sheet_uniform_fraction,
)
from .style import Collapsible, FormWidget


class SheetCard(QGroupBox):
    """Light sheet and mirror aiming, in mm at the sample.

    Its own group because it is its own board: it follows the galvo
    connection, not the ESP32 one. Everything a user sets is in mm; the
    DAC codes behind it live in the collapsed "Advanced" part. The mm come
    from the driver's nominal scaling and the Stand 6 raytrace
    (``sheet_geometry()`` in _devices/galvo.py) -- good for orientation, not a
    calibration.
    """

    def __init__(self, panel):
        super().__init__("Light sheet (galvo)")
        self.panel = panel
        vbox = QVBoxLayout(self)
        self.running = False

        # Status first: is anything moving right now?
        self.lbl_state = QLabel()
        self.lbl_state.setWordWrap(True)
        vbox.addWidget(self.lbl_state)

        # ---- the sheet ----
        form = QFormLayout()
        vbox.addLayout(form)
        self.combo_axis = QComboBox()
        self.combo_axis.addItem("Horizontal - X mirror (lower)", "X")
        self.combo_axis.addItem("Vertical - Y mirror (upper)", "Y")
        self.combo_axis.setToolTip(
            "Which mirror sweeps. X (DAC A, lower mirror) spreads the sheet "
            "along Y, Y (DAC B, upper mirror) along Z. The other mirror "
            "holds still and sets where the sheet sits.")
        form.addRow("Direction:", self.combo_axis)

        self.combo_shape = QComboBox()
        self.combo_shape.addItem(
            "Rounded triangle (recommended)", SHEET_SHAPES["rounded"])
        self.combo_shape.addItem(
            "Triangle - most even", SHEET_SHAPES["triangle"])
        self.combo_shape.addItem(
            "Sine - gentlest, ends brighter", SHEET_SHAPES["sine"])
        self.combo_shape.setToolTip(
            "How the mirror moves. Triangle: constant speed, so the sheet is "
            "evenly lit, but it reverses sharply. Sine: smoothest for the "
            "scanner, but the beam lingers at the ends, which come out "
            "brighter. Rounded triangle: constant speed over most of the "
            "length, smooth reversals.")
        form.addRow("Sweep shape:", self.combo_shape)

        self.spin_hz = QDoubleSpinBox()
        self.spin_hz.setRange(1.0, 5000.0)
        self.spin_hz.setDecimals(0)
        self.spin_hz.setSingleStep(50)
        self.spin_hz.setSuffix(" Hz")
        self.spin_hz.setValue(200)
        self.spin_hz.setToolTip(
            "Sweeps per second. Aim for several sweeps per camera exposure. "
            "Capped by the scanner speed limit (about 1 V/ms): the longer the "
            "sheet and the rounder the shape, the lower the cap.")
        form.addRow("Sweep rate:", self.spin_hz)

        max_mm = code_to_mm(DAC_FULL_CODE, "X")  # +5 V, the window's edge
        self.spin_length = QDoubleSpinBox()
        self.spin_length.setRange(0.0, 2 * max_mm)
        self.spin_length.setDecimals(2)
        self.spin_length.setSingleStep(0.1)
        self.spin_length.setSuffix(" mm")
        self.spin_length.setValue(1.7)
        self.spin_length.setToolTip(
            "How long the sheet is in the sample. 1.7 mm is +/-1 degree "
            "of mirror rotation. The optics pass the beam without loss up "
            f"to about {self._clear_mm('X'):.1f} mm (horizontal) / "
            f"{self._clear_mm('Y'):.1f} mm (vertical).")
        form.addRow("Sheet length:", self.spin_length)
        # The two limits on length, for the chosen direction: what the optics
        # pass without loss, and what the driver's +/-5 V can reach at all.
        self.lbl_limits = QLabel()
        self.lbl_limits.setWordWrap(True)
        self.lbl_limits.setToolTip(
            "Loss-free: the focus lens (12.7 mm, f 25 mm) passes the beam "
            "without clipping up to +/-3 deg (horizontal) / +/-4 deg "
            "(vertical) of mirror rotation (Stand 6 raytrace). Maximum: the "
            "driver's +/-5 V input at its factory scaling, +/-20 deg optical. "
            "Both nominal, not measured here.")
        form.addRow(self.lbl_limits)

        self.spin_shift = QDoubleSpinBox()
        self.spin_shift.setRange(-max_mm, max_mm)
        self.spin_shift.setDecimals(2)
        self.spin_shift.setSingleStep(0.1)
        self.spin_shift.setSuffix(" mm")
        self.spin_shift.setToolTip(
            "Shifts the sheet along its own length. 0 = centred on the "
            "mirror's rest position.")
        form.addRow("Centre shift:", self.spin_shift)

        self.spin_position = QDoubleSpinBox()
        self.spin_position.setRange(-max_mm, max_mm)
        self.spin_position.setDecimals(2)
        self.spin_position.setSingleStep(0.05)
        self.spin_position.setSuffix(" mm")
        self.spin_position.setToolTip(
            "Where the sheet sits across its length, set by the mirror that "
            "does not sweep. 0 = rest, the only position without holding "
            "current.")
        form.addRow("Sheet position:", self.spin_position)

        self.lbl_geometry = QLabel()
        self.lbl_geometry.setWordWrap(True)
        self.lbl_geometry.setToolTip(
            "Nominal: driver scaling +/-5 V = +/-10 deg mechanical (seller's "
            "figure, not measured here) and the Stand 6 raytrace, 0.87 / "
            "0.86 mm of sheet per mechanical degree.")
        form.addRow(self.lbl_geometry)

        row = QHBoxLayout()
        self.btn_on = QPushButton("Light sheet ON")
        self.btn_on.clicked.connect(self.switch_on)
        self.btn_off = QPushButton("OFF, to rest")
        self.btn_off.clicked.connect(self.switch_off)
        row.addWidget(self.btn_on)
        row.addWidget(self.btn_off)
        vbox.addLayout(row)

        # ---- aiming the mirrors by hand ----
        w_aim = FormWidget()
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
            w_aim.form.addRow(label, spin)
        row = QHBoxLayout()
        b_move = QPushButton("Move")
        b_move.clicked.connect(self.aim)
        b_rest = QPushButton("Both to rest")
        b_rest.clicked.connect(self.to_rest)
        row.addWidget(b_move)
        row.addWidget(b_rest)
        w_aim.form.addRow(row)
        vbox.addWidget(Collapsible("Point the beam by hand", w_aim))

        # ---- advanced: what the board is actually sent ----
        w_adv = FormWidget()

        self.lbl_codes = QLabel()
        self.lbl_codes.setWordWrap(True)
        w_adv.form.addRow("Sent to board:", self.lbl_codes)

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
            w_adv.form.addRow(label, spin)
        b_park = QPushButton("Hold these codes")
        b_park.clicked.connect(self.hold_codes)
        w_adv.form.addRow(b_park)
        vbox.addWidget(Collapsible("Advanced: DAC codes", w_adv))

        for w in (self.spin_length, self.spin_shift,
                  self.spin_position, self.spin_hz):
            w.valueChanged.connect(self._update_view)
        for w in (self.combo_axis, self.combo_shape):
            w.currentIndexChanged.connect(self._update_view)
        self.show_state("rest")
        self._update_view()

    @staticmethod
    def _clear_mm(axis: str) -> float:
        """Sheet length the optics pass without loss on ``axis``."""
        return (2 * OPTICS_CLEAR_DEG_MECH[axis] * SHEET_MM_PER_DEG_MECH[axis])

    def _axis(self) -> str:
        return self.combo_axis.currentData()

    def settings(self) -> dict:
        """The mm settings, converted to what GalvoScanner sends."""
        axis = self._axis()
        other = "Y" if axis == "X" else "X"
        return dict(
            center=mm_to_code(self.spin_shift.value(), axis),
            width=length_to_width(self.spin_length.value(), axis),
            hz=self.spin_hz.value(),
            rounding=self.combo_shape.currentData(),
            park=mm_to_code(self.spin_position.value(), other),
            axis=axis,
        )

    def _update_view(self, *_):
        """Refresh the readouts; mark settings changed while running."""
        axis = self._axis()
        clear_mm = self._clear_mm(axis)
        max_mm = 2 * code_to_mm(DAC_FULL_CODE, axis)
        self.spin_length.setMaximum(max_mm)
        self.lbl_limits.setText(
            f"<small>no loss at the lens up to <b>{clear_mm:.1f} mm</b> "
            f"(optics) &middot; longest possible <b>{max_mm:.1f} mm</b> "
            f"(driver &plusmn;5 V)</small>")
        kw = self.settings()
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
                     f"{even * self.spin_length.value():.1f} mm "
                     f"({even * 100:.0f} %)")
        self.lbl_geometry.setText(text)
        self.lbl_codes.setText(
            f"/sheet_act {axis}: centre {kw['center']}, width {kw['width']} "
            f"codes, {hz:.0f} Hz, round {kw['rounding']:.1f}; other axis "
            f"held at {kw['park']}.")
        if self.running:
            self.btn_on.setText("Apply changes")

    def show_state(self, state: str):
        """Show what the mirrors are doing: 'rest', 'held', 'running'."""
        self.running = state == "running"
        self.btn_on.setText("Light sheet ON")
        if state == "running":
            what = self.combo_axis.currentText().split(" - ")[0].lower()
            text = (f"<span style='color:#16a34a'>&#9679;</span> "
                    f"<b>Light sheet running</b> - {what}, "
                    f"{self.spin_length.value():.2f} mm")
        elif state == "held":
            text = ("<span style='color:#d08000'>&#9679;</span> "
                    "<b>Mirrors held off rest</b> - holding current flows")
        else:
            text = ("<span style='color:#6b7280'>&#9679;</span> "
                    "<b>Mirrors at rest</b> (0 V)")
        if self.panel.galvo is None:
            text = "<i>Connect the galvo board to use this section.</i>"
        self.lbl_state.setText(text)

    def _connected(self) -> bool:
        # The sheet is no longer on the ESP32: GALVO_ENABLED is off in the LSFT
        # firmware and its DAC pins now drive the rotation stepper, so there is
        # no fallback to offer here.
        if self.panel.galvo is None:
            show_info("Connect the galvo board first (Galvo port).")
            return False
        return True

    def switch_on(self):
        if not self._connected():
            return
        self.panel.galvo.set_sheet(**self.settings())
        if self.panel.galvo.light_sheet_on():
            self.show_state("running")
            if self.panel.galvo.sheet_hz is not None:
                self.lbl_state.setText(
                    self.lbl_state.text()
                    + f", {float(self.panel.galvo.sheet_hz):.0f} Hz")
        else:
            show_info("Galvo did not acknowledge - is it still scanning a "
                      "long frame? Try again.")

    def switch_off(self):
        if self._connected() and self.panel.galvo.light_sheet_off():
            self.show_state("rest")

    def aim(self):
        """Hold the beam at the two mm positions."""
        if not self._connected():
            return
        x = mm_to_code(self.spin_aim_x.value(), "X")
        y = mm_to_code(self.spin_aim_y.value(), "Y")
        if self.panel.galvo.park(x=x, y=y):
            at_rest = x == DAC_ZERO_CODE and y == DAC_ZERO_CODE
            self.show_state("rest" if at_rest else "held")
        else:
            show_info("Galvo did not acknowledge - try again.")

    def to_rest(self):
        self.spin_aim_x.setValue(0.0)
        self.spin_aim_y.setValue(0.0)
        self.switch_off()

    def hold_codes(self):
        """Hold both mirrors at raw codes (Advanced) - for the meter."""
        if not self._connected():
            return
        x, y = self.spin_hold_x.value(), self.spin_hold_y.value()
        if self.panel.galvo.park(x=x, y=y):
            at_rest = x == DAC_ZERO_CODE and y == DAC_ZERO_CODE
            self.show_state("rest" if at_rest else "held")
        else:
            show_info("Galvo did not acknowledge - try again.")
