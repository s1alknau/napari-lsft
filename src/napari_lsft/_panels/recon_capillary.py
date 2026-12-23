"""Remove the capillary from the reconstructed volume."""

import numpy as np
from napari.utils.notifications import show_info
from qtpy.QtWidgets import QDoubleSpinBox, QFormLayout, QGroupBox

from .._reconstruction import Capillary, cuts_the_sample, find_capillary, remove_capillary
from .recon_save import volume_layer
from .style import button, label


class CapillaryCard(QGroupBox):
    """Radius (found or typed) and the button. The volume stays as it is; what
    is left without the capillary becomes a layer of its own."""

    def __init__(self, viewer):
        super().__init__("Capillary")
        self.viewer = viewer
        self._source = self._result = None  # layers of the last removal
        form = QFormLayout(self)
        self.spin_radius = QDoubleSpinBox()
        self.spin_radius.setRange(0.0, 5000.0)
        self.spin_radius.setDecimals(1)
        self.spin_radius.setSuffix(" px")
        self.spin_radius.setSpecialValueText("find automatically")
        self.spin_radius.setToolTip(
            "Everything further out than this is removed, in voxels of the "
            "volume. 0 = find the inner edge of the wall. To correct it, type "
            "a radius and press the button again.")
        form.addRow("Radius:", self.spin_radius)
        self.btn_remove = button("Remove capillary", self.remove)
        form.addRow(self.btn_remove)
        self.lbl_found = label("The original volume is kept.", "hint")
        form.addRow(self.lbl_found)

    def _volume(self):
        """The layer to work on: never the result of an earlier removal."""
        layer = volume_layer(self.viewer)
        if layer is not None and layer is self._result and self._source in self.viewer.layers:
            return self._source
        return layer

    def remove(self):
        source = self._volume()
        if source is None:
            show_info("No reconstruction found. Run reconstruction first.")
            return
        volume = np.asarray(source.data)
        if volume.ndim != 3:
            show_info("The capillary can only be removed from a 3D volume.")
            return
        capillary = self._capillary(volume)
        if capillary is None:
            return
        self._show(source, remove_capillary(volume, capillary))
        cy, cz = (c - (n - 1) / 2.0 for c, n in zip(capillary.centre, volume.shape[1:]))
        self.lbl_found.setText(
            f"Removed from radius {capillary.radius:.1f} px, centre {cy:+.1f} / {cz:+.1f} px "
            "from the middle.")

    def _capillary(self, volume):
        """Found or typed; None after saying why not."""
        typed = self.spin_radius.value()
        found = find_capillary(volume)
        unsure = found is not None and cuts_the_sample(volume, found)
        if typed > 0:
            # The centre as found, if it is the same circle.
            if found is not None and (not unsure or abs(found.radius - typed) < 0.2 * typed):
                return Capillary(typed, found.centre, found.tilt)
            return Capillary(typed, tuple((n - 1) / 2.0 for n in volume.shape[1:]))
        if found is None:
            show_info("No capillary found. Type its radius under Capillary.")
            return None
        if unsure:
            show_info(f"The clearest circle has a radius of {found.radius:.1f} px, but bright "
                      "parts lie outside: it may be the sample. Nothing was removed. If it is "
                      "the capillary, type the radius under Capillary.")
            return None
        return found

    def _show(self, source, volume):
        if source is self._source and self._result in self.viewer.layers:
            self._result.data = volume
        else:
            self._source = source
            self._result = self.viewer.add_image(
                volume, name=f"{source.name} without capillary", scale=source.scale,
                translate=source.translate, rendering=source.rendering,
                colormap=source.colormap, gamma=source.gamma,
                contrast_limits=source.contrast_limits)
            self._result.contrast_limits_range = source.contrast_limits_range
        source.visible = False
        self._result.visible = True
