"""
napari widget for LSFT hardware control + acquisition.

This is the "control in the plugin" front-end: it drives the UC2 ESP32 directly
(laser / LED / galvo / rotation) and pulls camera frames from a swappable
source (ImSwitch over HTTP/stream, or a Daheng camera via gxipy). ImSwitch, if
used, only needs to provide the camera (see acquisition/LSFT_camera.json).

The acquisition runs in a background thread and its result (raw stack, and
optionally the reconstructed 3D volume) is shown in the napari viewer.

This file only puts the cards together; each lives in its own file in
``_panels``.
"""

from __future__ import annotations

from typing import Optional

from napari.utils.notifications import show_info
from qtpy.QtWidgets import QApplication, QHBoxLayout, QWidget

from ._devices.camera import FrameSource
from ._devices.galvo import GalvoScanner
from ._devices.lsft_board import ESP32Controller
from ._panels.boards import BoardsCard
from ._panels.camera import CameraCard
from ._panels.lasers import LasersCard
from ._panels.objective import ObjectiveCard
from ._panels.rotation import RotationCard
from ._panels.scan import ScanCard
from ._panels.sheet import SheetCard
from ._panels.stage import StagePanel
from ._panels.style import Collapsible, build_panel, finish_panel, label
from ._panels.tooltips import slow_tooltips


class LSFTControlWidget(QWidget):
    """LSFT hardware control + acquisition for napari.

    Holds the devices all cards share; None = not connected.
    """

    def __init__(self, napari_viewer):
        super().__init__()
        self.viewer = napari_viewer
        self.controller: Optional[ESP32Controller] = None
        self.galvo: Optional[GalvoScanner] = None
        self.source: Optional[FrameSource] = None

        self.boards = BoardsCard(self)
        self.objective = ObjectiveCard(self)
        self.camera = CameraCard(self)
        self.lasers = LasersCard(self)
        self.sheet = SheetCard(self)
        self.rotation = RotationCard(self)
        self.stage = StagePanel(self)
        self.scan = ScanCard(self)
        self._build_ui()

        app = QApplication.instance()
        if app is not None:  # a running thread must not outlive napari
            app.aboutToQuit.connect(self.stage.shutdown)
            app.aboutToQuit.connect(self.camera.release)
        slow_tooltips(self)

    def _build_ui(self):
        content, layout, footer = build_panel(self)
        layout.addWidget(label("LSFT Control", "title"))
        layout.addWidget(label("Connect, set up the light, then scan", "hint"))
        for card in (self.boards, self.camera, self.objective, self.lasers, self.sheet,
                     self.rotation, Collapsible("Stage and focus", self.stage), self.scan):
            layout.addWidget(card)
        layout.addStretch()

        # Always in reach, wherever the panel is scrolled to.
        footer.addWidget(self.scan.progress_bar)
        row = QHBoxLayout()
        row.addWidget(self.scan.btn_acquire, 2)
        row.addWidget(self.lasers.btn_all_off, 1)
        footer.addLayout(row)
        self.enable_board_cards(False)
        self.sheet.setEnabled(False)
        finish_panel(content)

    def enable_board_cards(self, enabled: bool):
        """Lasers and rotation need the LSFT board; a scan needs board and
        camera, which is checked when it starts."""
        self.lasers.setEnabled(enabled)
        self.rotation.setEnabled(enabled)

    def board_ready(self) -> bool:
        """Is there an LSFT board? Says so if not."""
        if self.controller is None:
            show_info("Connect the ESP32 first.")
            return False
        return True
