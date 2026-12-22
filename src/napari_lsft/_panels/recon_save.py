"""Save the reconstructed volume."""

from napari.utils.notifications import show_info
from qtpy.QtWidgets import QFileDialog, QGroupBox, QHBoxLayout

from .._writer import write_hdf5, write_tiff, write_zarr
from .style import button


#: Button, file dialog filter, writer.
FORMATS = (
    ("TIFF", "TIFF (*.tif *.tiff)", write_tiff),
    ("HDF5", "HDF5 (*.h5 *.hdf5)", write_hdf5),
    ("Zarr", "Zarr (*.zarr)", write_zarr),
)


class SaveCard(QGroupBox):
    """One button per file format."""

    def __init__(self, viewer):
        super().__init__("Save the volume")
        self.viewer = viewer
        row = QHBoxLayout(self)
        for name, pattern, write in FORMATS:
            row.addWidget(button(
                name, lambda _=False, args=(name, pattern, write): self.save(*args)))

    def _volume_layer(self):
        """The selected reconstruction, else the newest one."""
        found = [layer for layer in self.viewer.layers if "Reconstruction" in layer.name]
        active = self.viewer.layers.selection.active
        return active if active in found else found[-1] if found else None

    def save(self, name, pattern, write):
        layer = self._volume_layer()
        if layer is None:
            show_info("No reconstruction found. Run reconstruction first.")
            return
        path, _ = QFileDialog.getSaveFileName(self, f"Save {name}", "", pattern)
        if path:
            show_info(f"Saved {layer.name} to {write(path, layer.data, {})[0]}")
