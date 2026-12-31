"""Remove the capillary from the reconstructed volume: new ones by itself."""

from dataclasses import dataclass
from typing import Optional
from weakref import WeakKeyDictionary

import numpy as np
from napari.utils.notifications import show_info
from qtpy.QtCore import QSignalBlocker, QTimer
from qtpy.QtWidgets import QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout

from .._reconstruction import (Capillary, cuts_the_sample, display_limits, find_capillary,
                               remove_capillary)
from .recon_save import volume_layer
from .style import button, label, status_text


@dataclass
class _Radius:
    """What is known about one volume."""

    found: Optional[Capillary]
    unsure: bool   # bright parts lie outside: it may be the sample
    value: float   # in the field: as found, or typed

    @property
    def typed(self) -> bool:
        return self.found is None or self.value != round(self.found.radius, 1)


#: Known in both panels, as the one for the scan makes volumes too.
RADII = WeakKeyDictionary()     # volume layer: _Radius
SOURCES = WeakKeyDictionary()   # layer without capillary: volume layer


def _look(volume) -> _Radius:
    found = find_capillary(volume)
    return _Radius(found, found is not None and cuts_the_sample(volume, found),
                   0.0 if found is None else round(found.radius, 1))


def _show_without(viewer, source, volume, **shown):
    """What is left of ``source``, in a layer of its own or the one from before."""
    result = next((layer for layer in viewer.layers if SOURCES.get(layer) is source), None)
    if result is not None:
        result.data = volume
    else:
        result = viewer.add_image(volume, **{
            "name": f"{source.name} without capillary", "scale": source.scale,
            "translate": source.translate, "units": source.units,
            "metadata": dict(source.metadata), "rendering": source.rendering,
            "colormap": source.colormap, "blending": source.blending,
            "gamma": source.gamma, "contrast_limits": source.contrast_limits, **shown})
        result.contrast_limits_range = source.contrast_limits_range
        SOURCES[result] = source
    source.visible = False
    result.visible = True


def take_off_capillary(viewer, layers) -> str:
    """Show new volumes, the colours of one scan, without the capillary. The
    originals stay, hidden. Returns what was done, for the message.

    All colours lie in the same capillary, but not every one shows its wall:
    what one of them shows counts for all. Nothing is removed where that would
    take bright parts along: it may be the edge of the sample.
    """
    volumes = [np.asarray(layer.data) for layer in layers]
    radii = [_look(volume) for volume in volumes]
    RADII.update(zip(layers, radii))
    sure = [r.found for r in radii if r.found is not None and not r.unsure]
    if not sure:
        return "capillary not removed: " + (
            "no wall found" if all(r.found is None for r in radii)
            else "the edge found may be the sample's")
    wall = max(sure, key=lambda c: c.radius)
    for volume, radius in zip(volumes, radii):
        if (radius.found is None or radius.unsure) and cuts_the_sample(volume, wall):
            return "capillary not removed: bright parts lie outside it"
    for layer, volume, radius in zip(layers, volumes, radii):
        if radius.found is None or radius.unsure:
            radius = RADII[layer] = _Radius(wall, False, round(wall.radius, 1))
        rest = remove_capillary(volume, radius.found)
        _show_without(viewer, layer, rest, contrast_limits=display_limits(rest))
    return "capillary removed, the originals are hidden in the layer list"


class CapillaryCard(QGroupBox):
    """Radius and the button, to correct what was removed by itself. The radius
    is found for every volume and can be typed over. The volume stays as it is;
    what is left without the capillary becomes a layer of its own."""

    def __init__(self, viewer):
        super().__init__("Capillary")
        self.viewer = viewer
        self._layer = None                    # the volume the field is about
        form = QFormLayout(self)
        self.spin_radius = QDoubleSpinBox()
        self.spin_radius.setRange(0.0, 5000.0)
        self.spin_radius.setDecimals(1)
        self.spin_radius.setSuffix(" px")
        self.spin_radius.setSpecialValueText("none")
        self.spin_radius.setToolTip(
            "Everything further out than this is removed, in voxels of the "
            "volume. Filled in by itself with the inner edge of the wall; type "
            "another value to correct it.")
        self.spin_radius.valueChanged.connect(self._typed)
        self.btn_find = button("Find", self.find)
        self.btn_find.setToolTip("Look for the wall again and fill in its radius.")
        row = QHBoxLayout()
        row.addWidget(self.spin_radius, 1)
        row.addWidget(self.btn_find)
        form.addRow("Radius:", row)
        self.btn_remove = button("Remove capillary", self.remove)
        form.addRow(self.btn_remove)
        self.lbl_found = label("", "hint")
        form.addRow(self.lbl_found)

        # Only once napari is done with adding or selecting the layer.
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self._follow_volume)
        for event in (viewer.layers.events.inserted, viewer.layers.events.removed,
                      viewer.layers.selection.events.active):
            event.connect(self._layers_changed)
        self._show_radius()
        self._layers_changed()

    def _layers_changed(self, _event=None):
        self._later.start(0)

    def _volume(self):
        """The layer to work on: never the result of an earlier removal."""
        layer = volume_layer(self.viewer)
        source = SOURCES.get(layer) if layer is not None else None
        if source is not None and source in self.viewer.layers:
            layer = source
        return layer if layer is not None and layer.data.ndim == 3 else None

    def _follow_volume(self):
        """Fill in the radius of the volume that is chosen now."""
        layer = self._volume()
        if layer is self._layer:
            return
        self._layer = layer
        if layer is not None and layer not in RADII:
            self._search(layer)
        self._show_radius()

    def _search(self, layer):
        RADII[layer] = _look(np.asarray(layer.data))

    def _show_radius(self):
        radius = RADII.get(self._layer) if self._layer is not None else None
        with QSignalBlocker(self.spin_radius):  # not typed
            self.spin_radius.setValue(0.0 if radius is None else radius.value)
        self._show_state()

    def _show_state(self):
        if self._layer is None:
            self.lbl_found.setText("The radius is found as soon as there is a volume.")
            return
        name, radius = self._layer.name, RADII[self._layer]
        if radius.found is None:
            text = (f"{name}: set by hand." if radius.value > 0 else
                    status_text("warn", f"{name}: no wall found, type the radius."))
        elif radius.typed:
            text = f"{name}: set by hand, found was {radius.found.radius:.1f} px."
        elif radius.unsure:
            text = status_text("warn", f"{name}: bright parts lie outside this radius.",
                               "It may be the edge of the sample. Check it before removing.")
        else:
            text = f"{name}: inner edge of the wall found."
        self.lbl_found.setText(text)

    def _typed(self, value):
        if self._layer is not None:
            RADII[self._layer].value = value
            self._show_state()

    def find(self):
        """Look again, also when a radius was typed."""
        self._follow_volume()
        if self._layer is None:
            show_info("No reconstruction found. Run reconstruction first.")
            return
        self._search(self._layer)
        self._show_radius()

    def remove(self):
        self._follow_volume()
        source = self._layer
        if source is None:
            show_info("No reconstruction found. Run reconstruction first.")
            return
        volume, radius = np.asarray(source.data), RADII[source]
        if radius.value <= 0:
            show_info("No capillary found. Type its radius under Capillary.")
            return
        capillary = self._capillary(volume, radius)
        _show_without(self.viewer, source, remove_capillary(volume, capillary))
        if radius.unsure and not radius.typed:
            show_info("Bright parts were removed as well: the radius may be the edge of the "
                      "sample. The original volume is kept.")
        cy, cz = (c - (n - 1) / 2.0 for c, n in zip(capillary.centre, volume.shape[1:]))
        self.lbl_found.setText(
            f"{source.name}: removed from radius {capillary.radius:.1f} px, centre "
            f"{cy:+.1f} / {cz:+.1f} px from the middle. The original is kept.")

    @staticmethod
    def _capillary(volume, radius: _Radius) -> Capillary:
        """The radius in the field, around the centre as found if it is the
        same circle, else around the middle."""
        found, value = radius.found, radius.value
        if found is not None and (not radius.unsure or abs(found.radius - value) < 0.2 * value):
            return Capillary(value, found.centre, found.tilt)
        return Capillary(value, tuple((n - 1) / 2.0 for n in volume.shape[1:]))
