"""The four laser lines."""

from __future__ import annotations

from qtpy.QtWidgets import (
    QDoubleSpinBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout,
)

from .style import button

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

#: LASERid -> name, also of the files and layers of a scan in several colours.
LINE_NAMES = {channel: f"{nm} nm" for nm, channel, _colour in LASER_LINES}

#: Indicator colour while a line is off.
_LED_OFF = "#3a3a3a"


def _led_style(colour: str, on: bool) -> str:
    """Stylesheet for the little round on-air lamp next to a laser line."""
    if on:
        return (f"background-color: {colour}; border-radius: 8px; "
                f"border: 1px solid {colour};")
    return f"background-color: {_LED_OFF}; border-radius: 8px; border: 1px solid #555;"


class LasersCard(QGroupBox):
    """One row per wavelength: lamp, power, toggle.

    The four PWM channels are independent in firmware, so any combination
    can be on at once -- which the old single-selection dropdown hid. Each
    row therefore owns its own state, and the lamp shows it: with several
    lines lit, a label saying which one is "selected" would be a lie.
    """

    def __init__(self, panel):
        super().__init__("Illumination")
        self.panel = panel
        outer = QVBoxLayout(self)

        self.rows = {}  # channel -> (lamp, spinbox, button)
        self._exposure = {}  # channel -> spinbox, for a Daheng camera only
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
                lambda v, c=channel: self._power_changed(c, v))
            row.addWidget(spin)

            ms = QDoubleSpinBox()
            ms.setRange(0.0, 1000.0)
            ms.setDecimals(1)
            ms.setSuffix(" ms")
            ms.setSpecialValueText("as set")
            ms.setKeyboardTracking(False)
            ms.setToolTip(
                "Exposure for this line in a scan with one image per laser line. "
                "0: the camera's own setting.")
            row.addWidget(ms)
            self._exposure[channel] = ms

            # The button says what a click will *do*; the lamp says what the
            # line is doing. A button reading "ON" next to a dark lamp is
            # unambiguous -- one reading "OFF" next to a dark lamp is not.
            btn = QPushButton("ON")
            btn.setCheckable(True)
            btn.setFixedWidth(56)
            btn.toggled.connect(lambda on, c=channel: self._toggled(c, on))
            row.addWidget(btn)

            outer.addLayout(row)
            self.rows[channel] = (lamp, spin, btn)

        # The control widget puts it in the footer: in reach at any scroll position.
        self.btn_all_off = button("Lasers OFF", self.all_off, "danger")
        self.btn_all_off.setToolTip("Switches all four laser lines off.")

        def show_exposure(*_):
            for ms in self._exposure.values():
                ms.setVisible(panel.camera.combo_source.currentData() == "gxipy")
        panel.camera.combo_source.currentIndexChanged.connect(show_exposure)
        show_exposure()

    def exposures(self) -> dict:
        """{LASERid: milliseconds} for the lines that have their own."""
        return {ch: ms.value() for ch, ms in self._exposure.items() if ms.value() > 0}

    def show_exposures(self, exposures: dict):
        """Show {LASERid: milliseconds}, e.g. after rounding to whole sweeps."""
        for channel, ms in exposures.items():
            self._exposure[channel].setValue(ms)

    def lines_on(self) -> dict:
        """{LASERid: power} for every line currently switched on."""
        return {ch: spin.value()
                for ch, (_lamp, spin, btn) in self.rows.items()
                if btn.isChecked()}

    def _set_lamp(self, channel: int, on: bool):
        lamp, _spin, btn = self.rows[channel]
        colour = next(c for _nm, ch, c in LASER_LINES if ch == channel)
        lamp.setStyleSheet(_led_style(colour, on))
        btn.setText("OFF" if on else "ON")

    def _toggled(self, channel: int, on: bool):
        if not self.panel.board_ready():
            # Roll the button back rather than lighting a lamp for a laser
            # that was never commanded.
            _lamp, _spin, btn = self.rows[channel]
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
            self._set_lamp(channel, False)
            return
        _lamp, spin, _btn = self.rows[channel]
        if on:
            self.panel.controller.laser_on(spin.value(), channel)
        else:
            self.panel.controller.laser_off(channel)
        self._set_lamp(channel, on)

    def _power_changed(self, channel: int, value: int):
        """Follow the slider live, but only for a line that is already on."""
        _lamp, _spin, btn = self.rows[channel]
        if btn.isChecked() and self.panel.controller is not None:
            self.panel.controller.laser_on(value, channel)

    def all_off(self):
        for channel, (_lamp, _spin, btn) in self.rows.items():
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
            self._set_lamp(channel, False)
            if self.panel.controller is not None:
                try:
                    self.panel.controller.laser_off(channel)
                except Exception:  # noqa: BLE001
                    pass
