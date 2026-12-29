"""The two microcontrollers: LSFT board (lasers, rotation) and galvo board."""

from __future__ import annotations

from napari.utils.notifications import show_info
from qtpy.QtWidgets import (
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
)

from .._devices.galvo import GalvoNotAvailable, GalvoScanner
from .._devices.lsft_board import ESP32Controller, ESP32NotAvailable
from .style import status_text


class BoardsCard(QGroupBox):
    """The two microcontrollers, together: they are what has to be live
    before anything else in this panel does something.
    """

    def __init__(self, panel):
        super().__init__("Controller boards")
        self.panel = panel
        form = QFormLayout(self)

        # LSFT board: lasers + capillary rotation.
        # COM4, not "auto": UC2-REST's search opens every port in turn with
        # pyserial's defaults -- the galvo board's COM7 included, which resets
        # it and sends it foreign commands. "auto" still works if typed in.
        self.edit_lsft_port = QLineEdit("COM4")
        self.edit_lsft_port.setToolTip(
            "Port of the LSFT board (lasers, rotation): COM4 on this rig. "
            "'auto' searches all ports - including the galvo board's, which "
            "that resets; connect the galvo first if you use it.")
        self.edit_lsft_port.setMaximumWidth(70)
        row_esp = QHBoxLayout()
        row_esp.addWidget(self.edit_lsft_port)
        self.btn_connect_lsft = QPushButton("Connect")
        self.btn_connect_lsft.clicked.connect(self.connect_lsft)
        row_esp.addWidget(self.btn_connect_lsft)
        # Disconnecting is not just tidiness: the port stays locked while the
        # widget holds it, so nothing else -- a bench script, a second napari
        # -- can reach the board until it is released.
        self.btn_disconnect_lsft = QPushButton("Disconnect")
        self.btn_disconnect_lsft.setEnabled(False)
        self.btn_disconnect_lsft.clicked.connect(self.disconnect_lsft)
        row_esp.addWidget(self.btn_disconnect_lsft)
        form.addRow("LSFT board:", row_esp)
        self.lbl_lsft = QLabel(status_text("off", "Not connected"))
        self.lbl_lsft.setWordWrap(True)
        form.addRow("", self.lbl_lsft)

        # Galvo scanner: a second board on its own port. It has no usable
        # auto-detection -- it enumerates as a bare USB-Serial/JTAG device.
        self.edit_galvo_port = QLineEdit("COM7")
        self.edit_galvo_port.setMaximumWidth(70)
        self.edit_galvo_port.setToolTip("Port of the galvo board: COM7 on this rig.")
        row_galvo = QHBoxLayout()
        row_galvo.addWidget(self.edit_galvo_port)
        self.btn_connect_galvo = QPushButton("Connect")
        self.btn_connect_galvo.clicked.connect(self.connect_galvo)
        row_galvo.addWidget(self.btn_connect_galvo)
        # Releases COM7 for a bench script or a flash -- mirrors parked at
        # rest first, since the board keeps whatever it was last told.
        self.btn_disconnect_galvo = QPushButton("Disconnect")
        self.btn_disconnect_galvo.setEnabled(False)
        self.btn_disconnect_galvo.clicked.connect(self.disconnect_galvo)
        row_galvo.addWidget(self.btn_disconnect_galvo)
        form.addRow("Galvo board:", row_galvo)
        self.lbl_galvo = QLabel(status_text("off", "Not connected"))
        self.lbl_galvo.setWordWrap(True)
        form.addRow("", self.lbl_galvo)

    def connect_lsft(self):
        try:
            # Steps per turn and the axis are properties of the rig, not
            # choices: the capillary always hangs on the A axis, and its
            # resolution is whatever one motor step is (see STEPS_PER_TURN).
            self.panel.controller = ESP32Controller(
                serialport=self.edit_lsft_port.text().strip() or "COM4",
            ).connect()
        except ESP32NotAvailable as e:
            self.panel.controller = None
            self.lbl_lsft.setText(status_text("off", "Not connected"))
            show_info(str(e))
            return
        state = "Connected" if self.panel.controller.is_connected else "Mock - no hardware"
        # Name the board that actually answered: with two ESP32s on the bench,
        # "connected" alone hides which one is listening.
        self.lbl_lsft.setText(
            status_text("ok" if self.panel.controller.is_connected else "warn",
                        state, self.panel.controller.identify())
        )
        self.panel.enable_board_cards(True)
        self.btn_connect_lsft.setEnabled(False)
        self.btn_disconnect_lsft.setEnabled(True)

    def disconnect_lsft(self):
        """Release the port -- every laser off first.

        Closing the port does not switch anything off: the firmware keeps its
        PWM channels exactly as they were, so a line left lit would stay lit
        with nothing able to command it. So the lasers go out first, and only
        then the port closes.
        """
        self.panel.lasers.all_off()
        if self.panel.stage.uses_board(self.panel.controller):
            self.panel.stage.disconnect_stage()  # its motors hang on this board
        if self.panel.controller is not None:
            try:
                self.panel.controller.close()
            except Exception:  # noqa: BLE001 - releasing the port must not raise
                pass
        self.panel.controller = None
        self.lbl_lsft.setText(status_text("off", "Not connected"))
        self.panel.enable_board_cards(False)
        self.btn_connect_lsft.setEnabled(True)
        self.btn_disconnect_lsft.setEnabled(False)

    def connect_galvo(self):
        try:
            # connect() checks the firmware's DAC mapping and parks both
            # mirrors at rest; nothing sweeps until "Light sheet ON".
            self.panel.galvo = GalvoScanner(
                port=self.edit_galvo_port.text().strip() or "COM7",
            ).connect()
        except GalvoNotAvailable as e:
            self.panel.galvo = None
            self.lbl_galvo.setText(status_text("off", "Not connected"))
            show_info(str(e))
            return
        self.lbl_galvo.setText(status_text("ok", "Connected", self.panel.galvo.identify()))
        self.panel.sheet.setEnabled(True)
        self.panel.sheet.show_state("rest")
        self.btn_connect_galvo.setEnabled(False)
        self.btn_disconnect_galvo.setEnabled(True)

    def disconnect_galvo(self):
        """Park both mirrors at rest, then release the port.

        The port now closes without resetting the board, so the board keeps
        whatever it was last told -- a running sheet would keep sweeping with
        nothing able to stop it but the 24 V. So the mirrors go to rest first.
        """
        if self.panel.galvo is not None:
            try:
                if not self.panel.galvo.light_sheet_off():
                    show_info("Galvo did not confirm 'mirrors to rest' - "
                              "check the scanners before leaving them.")
            except Exception:  # noqa: BLE001 - releasing the port must not raise
                show_info("Could not park the mirrors - check the scanners.")
            try:
                self.panel.galvo.close()
            except Exception:  # noqa: BLE001
                pass
        self.panel.galvo = None
        self.panel.sheet.show_state("rest")
        self.lbl_galvo.setText(status_text("off", "Not connected"))
        self.panel.sheet.setEnabled(False)
        self.btn_connect_galvo.setEnabled(True)
        self.btn_disconnect_galvo.setEnabled(False)
