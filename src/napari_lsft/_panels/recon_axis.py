"""Rotation axis and corrections of the frames."""

from napari.utils.notifications import show_info
from qtpy.QtWidgets import QCheckBox, QDoubleSpinBox

from .._reconstruction import estimate_rotation_axis
from .recon_data import DataCard
from .style import FormWidget, button


class AxisSettings(FormWidget):
    """Rotation axis, wobble, brightness, direction of rotation."""

    def __init__(self, data: DataCard):
        super().__init__()
        self.data = data

        self.chk_auto_center = QCheckBox("Auto-detect axis position and tilt")
        self.chk_auto_center.setChecked(True)
        self.chk_auto_center.setToolTip(
            "Compares frames 180 deg apart (mirror images about the axis) band "
            "by band along the capillary: gives the axis position to a "
            "fraction of a pixel and its tilt. A full 360 deg scan has many "
            "such pairs; a 180 deg scan has one (first and last frame).")

        self.spin_center_offset = QDoubleSpinBox()
        self.spin_center_offset.setRange(-500, 500)
        self.spin_center_offset.setValue(0.0)
        self.spin_center_offset.setDecimals(1)
        self.spin_center_offset.setSuffix(" px")

        self.spin_axis_tilt = QDoubleSpinBox()
        self.spin_axis_tilt.setRange(-1.0, 1.0)
        self.spin_axis_tilt.setDecimals(4)
        self.spin_axis_tilt.setSingleStep(0.001)
        self.spin_axis_tilt.setValue(0.0)
        self.spin_axis_tilt.setSuffix(" px/row")
        self.spin_axis_tilt.setToolTip(
            "How far the axis moves sideways per detector row: the capillary "
            "is not parallel to the pixel columns. Used when auto-detect is off.")

        self.chk_wobble = QCheckBox("Correct wobble")
        self.chk_wobble.setChecked(True)
        self.chk_wobble.setToolTip(
            "Finds how far the sample jumps sideways from frame to frame and "
            "shifts each frame back. A swing of exactly once per turn is left "
            "alone: a sample beside the axis looks like that. Needs a scan of "
            "180 deg or more, best 360. Movement across the sheet cannot be "
            "corrected.")

        self.chk_normalize = QCheckBox("Even out frame brightness")
        self.chk_normalize.setChecked(False)
        self.chk_normalize.setToolTip(
            "Against laser drift and bleaching: scales each frame so the "
            "sample along the rotation axis -- the same in every frame -- is "
            "equally bright. Skipped if there is too little signal on the axis.")

        self.chk_reverse = QCheckBox("Reverse rotation direction")
        self.chk_reverse.setChecked(False)
        self.chk_reverse.setToolTip(
            "If the stage turns the other way than assumed, the volume comes "
            "out mirrored. Check once with an asymmetric sample.")

        self.btn_estimate_cor = button("Measure now", self.measure)
        self.btn_estimate_cor.setToolTip(
            "Finds the axis position and tilt in the selected stack and "
            "enters them here.")
        self.form.addRow(self.chk_auto_center)
        self.form.addRow("Axis offset:", self.spin_center_offset)
        self.form.addRow("Axis tilt:", self.spin_axis_tilt)
        self.form.addRow("", self.btn_estimate_cor)
        self.form.addRow(self.chk_wobble)
        self.form.addRow(self.chk_normalize)
        self.form.addRow(self.chk_reverse)

        self.chk_auto_center.toggled.connect(self._update_enabled)
        self._update_enabled()

    def _update_enabled(self, *_):
        manual = not self.chk_auto_center.isChecked()
        self.spin_center_offset.setEnabled(manual)
        self.spin_axis_tilt.setEnabled(manual)

    def params(self) -> dict:
        """For ``reconstruct_volume``."""
        return dict(
            auto_center=self.chk_auto_center.isChecked(),
            center_offset=self.spin_center_offset.value(),
            axis_tilt=self.spin_axis_tilt.value(),
            correct_wobble=self.chk_wobble.isChecked(),
            normalize=self.chk_normalize.isChecked(),
            reverse_rotation=self.chk_reverse.isChecked(),
        )

    def measure(self):
        """Find the axis now and enter it."""
        data = self.data.stack()
        if data is None:
            return
        ax = estimate_rotation_axis(data, *self.data.angles())
        self.spin_center_offset.setValue(ax["offset"])
        self.spin_axis_tilt.setValue(ax["tilt"])
        show_info(f"Axis offset {ax['offset']:+.2f} px, tilt "
                  f"{ax['tilt']:+.4f} px/row ({ax['method']})"
                  + (f" - {ax['warning']}" if ax["warning"] else ""))
