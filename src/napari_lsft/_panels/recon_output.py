"""Size of the volume, speed and filters."""

from typing import Optional

import numpy as np
from qtpy.QtWidgets import QComboBox, QDoubleSpinBox, QSpinBox

from .style import FormWidget


#: Slices smaller than this show nothing of a sample.
SMALLEST_SLICE = 32


class OutputSettings(FormWidget):
    """Size, speed and simple filters."""

    def __init__(self):
        super().__init__()
        self.spin_output_size = QSpinBox()
        # 0 = auto (the detector width). The range used to start at 32, so
        # "auto" could never be chosen and every slice came out 32 x 32.
        self.spin_output_size.setRange(0, 4096)
        self.spin_output_size.setSpecialValueText("auto")
        self.spin_output_size.setValue(0)
        self.form.addRow("Output size:", self.spin_output_size)

        self.spin_downsample = QDoubleSpinBox()
        self.spin_downsample.setRange(0.05, 1.0)
        self.spin_downsample.setValue(1.0)
        self.spin_downsample.setSingleStep(0.1)
        self.spin_downsample.setToolTip(
            "Makes the frames smaller first: 0.5 = half the size, about 8 times "
            "less volume. Leave all other settings as they are for full "
            "resolution; they are converted.")
        self.form.addRow("Downsample:", self.spin_downsample)

        self.combo_interp = QComboBox()
        self.combo_interp.addItems(["Linear (1)", "Cubic (3)"])
        self.combo_interp.setCurrentIndex(1)
        self.form.addRow("Interpolation:", self.combo_interp)

        self.spin_workers = QSpinBox()
        self.spin_workers.setRange(1, 32)
        self.spin_workers.setValue(4)
        self.form.addRow("Threads:", self.spin_workers)

        self.spin_pre_sigma = QDoubleSpinBox()
        self.spin_pre_sigma.setRange(0, 10)
        self.spin_pre_sigma.setValue(0.0)
        self.spin_pre_sigma.setSingleStep(0.5)
        self.form.addRow("Blur before (σ):", self.spin_pre_sigma)

        self.spin_post_sigma = QDoubleSpinBox()
        self.spin_post_sigma.setRange(0, 10)
        self.spin_post_sigma.setValue(0.0)
        self.spin_post_sigma.setSingleStep(0.5)
        self.form.addRow("Blur after (σ):", self.spin_post_sigma)

    def volume_shape(self, frame_shape) -> tuple:
        """Voxels of the volume that frames of this shape (X, Y) give."""
        n_x, n_y = (int(np.round(n * self.spin_downsample.value())) for n in frame_shape)
        size = self.spin_output_size.value() or n_y
        return n_x, size, size

    def problem(self, frame_shape) -> Optional[str]:
        """Why these settings leave next to nothing of the sample, or None."""
        shape = self.volume_shape(frame_shape)
        if shape[1] >= min(SMALLEST_SLICE, frame_shape[1]):
            return None
        return (f"The volume would have only {' x '.join(map(str, shape))} voxels. Set "
                "Downsample to 1 and Output size to auto under 'Output and filters'.")

    def params(self) -> dict:
        """For ``reconstruct_volume``."""
        return dict(
            output_size=self.spin_output_size.value() or None,  # 0 = auto
            downsample=self.spin_downsample.value(),
            interpolation_order=1 if self.combo_interp.currentIndex() == 0 else 3,
            n_workers=self.spin_workers.value(),
            pre_filter_sigma=self.spin_pre_sigma.value(),
            post_filter_sigma=self.spin_post_sigma.value(),
        )
