"""Turning the capillary by hand."""

from __future__ import annotations

from qtpy.QtWidgets import (
    QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton,
)

from .style import set_role


class RotationCard(QGroupBox):
    """Turning the capillary by hand."""

    def __init__(self, panel):
        super().__init__("Rotation (A axis)")
        self.panel = panel
        form = QFormLayout(self)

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
        b_stop = set_role(QPushButton("Stop"), "danger"); b_stop.clicked.connect(self._stop_turning)
        b_pos = QPushButton("Read pos"); b_pos.clicked.connect(self._read_pos)
        row2.addWidget(b_zero); row2.addWidget(b_stop); row2.addWidget(b_pos)
        form.addRow(row2)
        self.lbl_pos = QLabel("Position: -")
        form.addRow(self.lbl_pos)

    def _rotate(self, sign):
        if self.panel.board_ready():
            self.panel.controller.rotate(sign * self.spin_jog.value(), blocking=False)

    def _zero(self):
        if self.panel.board_ready():
            self.panel.controller.zero_rotation()
            self.lbl_pos.setText("Position: 0.0°")

    def _stop_turning(self):
        if self.panel.board_ready():
            self.panel.controller.stop(axis=self.panel.controller.rotation_axis)

    def _read_pos(self):
        if self.panel.board_ready():
            self.lbl_pos.setText(f"Position: {self.panel.controller.rotation_position():.2f}°")
