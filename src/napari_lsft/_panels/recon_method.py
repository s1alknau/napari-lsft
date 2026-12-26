"""Reconstruction method and the settings of the multi-view fusion."""

from typing import Optional

from qtpy.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QSpinBox,
)

from .._reconstruction import FusionSettings, Optics, gpu_name
from .style import Collapsible, FormWidget, label


#: Light sheets to choose from: name, (thickness FWHM, Rayleigh length, thinnest
#: point) in um, and the pixel size in um where it is known.
SHEETS = (
    # From the ray trace of the adapter (lenses f = 13 and 25 mm, fibre NA 0.22,
    # water in the chamber), not measured. Its profile is rather flat-topped,
    # 180 um at half maximum; 130 um is the Gaussian of the same spread, which
    # is what the fusion calculates with.
    ("LSFT adapter (calculated)", (130.0, 1400.0, 0.0), None),
    ("Simulation: small phantom", (2.4, 0.0, 0.0), 1.0),
    ("Simulation: test scene", (14.0, 0.0, 0.0), 4.0),
)


def voxel_um(about: dict) -> float:
    """Pixel size in um of a scan with this metadata, 0 if unknown."""
    sheets = {name: pixel for name, _shape, pixel in SHEETS}
    return sheets.get(about.get("light_sheet")) or about.get("pixel_um") or 0.0


class FusionDetails(FormWidget):
    """The fusion's finer settings: corrections, smoothing, image model."""

    def __init__(self):
        super().__init__()

        self.chk_background = QCheckBox("Remove background and scattered light")
        self.chk_background.setChecked(True)
        self.chk_background.setToolTip(
            "Takes off the camera offset and models a smooth background per "
            "view (scattered light). In simulation the largest single gain.")

        self.chk_register = QCheckBox("Refine each view's position")
        self.chk_register.setChecked(True)
        self.chk_register.setToolTip(
            "Re-aligns every view against the current estimate a few times "
            "during the fusion: corrects wobble and jitter. About 1.5x slower.")

        self.spin_fusion_tv = QDoubleSpinBox()
        self.spin_fusion_tv.setRange(0.0, 0.1)
        self.spin_fusion_tv.setDecimals(3)
        self.spin_fusion_tv.setSingleStep(0.002)
        self.spin_fusion_tv.setValue(0.006)
        self.spin_fusion_tv.setToolTip(
            "Edge-preserving smoothing (total variation). Keeps noise from "
            "growing over many passes while edges stay sharp. 0 = off; "
            "0.004-0.01 worked best in simulation; too high flattens detail.")

        self.combo_reg = QComboBox()
        self.combo_reg.addItem("Sharp edges (TV)", "tv")
        self.combo_reg.addItem("Soft gradients (Hessian)", "hessian")
        self.combo_reg.setToolTip(
            "Smoothing type. TV kept cells sharpest in simulation; Hessian "
            "avoids staircase edges but blurred small cells there.")

        self.chk_fusion_accel = QCheckBox("Accelerate")
        self.chk_fusion_accel.setChecked(False)
        self.chk_fusion_accel.setToolTip(
            "Extrapolates along the last update (Biggs-Andrews): faster, but "
            "grainier in the simulation. Off by default.")

        self.spin_det_blur = QDoubleSpinBox()
        self.spin_det_blur.setRange(0.0, 50.0)
        self.spin_det_blur.setDecimals(2)
        self.spin_det_blur.setSingleStep(0.25)
        self.spin_det_blur.setValue(0.0)
        self.spin_det_blur.setSuffix(" µm")
        self.spin_det_blur.setToolTip(
            "In-focus blur of the objective (Gaussian sigma): about "
            "0.21 * wavelength / NA, e.g. 0.55 um for green light and NA 0.2. "
            "0 = not modelled.")

        self.spin_det_na = QDoubleSpinBox()
        self.spin_det_na.setRange(0.0, 1.0)
        self.spin_det_na.setDecimals(3)
        self.spin_det_na.setSingleStep(0.01)
        self.spin_det_na.setValue(0.0)
        self.spin_det_na.setToolTip(
            "NA of the objective. Sheet parts away from the focal plane are "
            "blurred more (defocus); the fusion takes that out. 0 = not "
            "modelled.")

        self.spin_rayleigh = QDoubleSpinBox()
        self.spin_rayleigh.setRange(0.0, 100000.0)
        self.spin_rayleigh.setDecimals(0)
        self.spin_rayleigh.setValue(0.0)
        self.spin_rayleigh.setSuffix(" µm")
        self.spin_rayleigh.setToolTip(
            "Distance from the thinnest point at which the sheet is 1.41x "
            "thicker, from the optical design or measured with beads. "
            "0 = same thickness everywhere.")

        self.spin_waist = QDoubleSpinBox()
        self.spin_waist.setRange(-100000.0, 100000.0)
        self.spin_waist.setDecimals(0)
        self.spin_waist.setValue(0.0)
        self.spin_waist.setSuffix(" µm")
        self.spin_waist.setToolTip(
            "Where the sheet is thinnest, counted from the rotation axis along "
            "the image rows (positive = right). 0 if the focus lens is set so "
            "that the thinnest point lies on the axis.")

        self.chk_atten_auto = QCheckBox("Estimate attenuation from the data")
        self.chk_atten_auto.setToolTip(
            "Finds the tissue attenuation and its geometry with short test "
            "fusions on the brightest part of the sample (a few minutes on "
            "full-size data). Needs the background model to be reliable.")

        self.spin_atten = QDoubleSpinBox()
        self.spin_atten.setRange(0.0, 20.0)
        self.spin_atten.setDecimals(2)
        self.spin_atten.setSingleStep(0.1)
        self.spin_atten.setValue(0.0)
        self.spin_atten.setSuffix(" /100 µm")
        self.spin_atten.setToolTip(
            "Light lost in the tissue, per 100 um of path "
            "(1 = the light drops to 37 % over 100 um). Both the sheet going in "
            "and the fluorescence going out are corrected. 0 = off.")

        self.chk_sheet_high = QCheckBox("Sheet enters from the right of the image")
        self.chk_sheet_high.setToolTip("Geometry for the attenuation correction.")
        self.chk_cam_flip = QCheckBox("Camera on the other side")
        self.chk_cam_flip.setToolTip(
            "Geometry for the attenuation correction: toggle if the correction "
            "makes one side of the sample darker instead of evening it out.")

        self.form.addRow(self.chk_background)
        self.form.addRow(self.chk_register)
        self.form.addRow("Smoothing:", self.spin_fusion_tv)
        self.form.addRow("Smoothing type:", self.combo_reg)
        self.form.addRow(self.chk_fusion_accel)
        self.form.addRow(label("Optics", "heading"))
        self.form.addRow("Objective blur:", self.spin_det_blur)
        self.form.addRow("Objective NA:", self.spin_det_na)
        self.form.addRow("Rayleigh length:", self.spin_rayleigh)
        self.form.addRow("Sheet waist:", self.spin_waist)
        self.form.addRow(label("Light lost in the tissue", "heading"))
        self.form.addRow(self.chk_atten_auto)
        self.form.addRow("Attenuation:", self.spin_atten)
        self.form.addRow(self.chk_sheet_high)
        self.form.addRow(self.chk_cam_flip)

        self.chk_atten_auto.toggled.connect(self._update_enabled)

    def _update_enabled(self, *_):
        """An estimated attenuation replaces the typed one and its geometry."""
        for w in (self.spin_atten, self.chk_sheet_high, self.chk_cam_flip):
            w.setEnabled(not self.chk_atten_auto.isChecked())

    def optics(self, pixel_um: float) -> Optics:
        """In pixels of ``pixel_um`` um, as the calculation needs it."""
        return Optics(
            det_blur_px=self.spin_det_blur.value() / pixel_um,
            det_na=self.spin_det_na.value(),
            attenuation=("auto" if self.chk_atten_auto.isChecked()
                         else self.spin_atten.value() / 100.0 * pixel_um),
            sheet_from_high=self.chk_sheet_high.isChecked(),
            camera_flip=self.chk_cam_flip.isChecked(),
            sheet_rayleigh=self.spin_rayleigh.value() / pixel_um,
            sheet_waist=self.spin_waist.value() / pixel_um,
        )


class MethodCard(QGroupBox):
    """Direct or fusion, and what most runs need to set for it.

    The finer settings are in ``details_card``, which the panel places
    further down; it shows only while the fusion is chosen.
    """

    def __init__(self):
        super().__init__("Method")
        form = QFormLayout(self)
        self.combo_method = QComboBox()
        self.combo_method.addItem("Direct (fast)", "polar")
        self.combo_method.addItem("Multi-view fusion (sharper, slow)", "fusion")
        self.combo_method.setToolTip(
            "Direct maps every frame as an infinitely thin section. Fusion "
            "models the sheet thickness and combines all angles "
            "(Richardson-Lucy): detail finer than the sheet, minutes to hours "
            "per volume -- downsample first for a quick look.")
        form.addRow("Method:", self.combo_method)

        self._basics = FormWidget()
        self._basics.form.setContentsMargins(0, 0, 0, 0)
        self.spin_pixel = QDoubleSpinBox()
        self.spin_pixel.setRange(0.0, 100.0)
        self.spin_pixel.setDecimals(3)
        self.spin_pixel.setSingleStep(0.1)
        self.spin_pixel.setSuffix(" µm")
        self.spin_pixel.setSpecialValueText("please enter")
        self.spin_pixel.setToolTip(
            "Size of one image pixel in the sample: camera pixel x binning / "
            "magnification. Example: 2.4 um x 4 / 10 = 0.96 um. Changes with "
            "binning and objective, not with 'Downsample'. Filled in by itself "
            "if the objective was measured in the control panel.")
        self._basics.form.addRow("Pixel size:", self.spin_pixel)
        self.lbl_pixel_from = label("", "hint")
        self._basics.form.addRow("", self.lbl_pixel_from)
        self.combo_sheet = QComboBox()
        for name, _shape, _pixel in SHEETS:
            self.combo_sheet.addItem(name, name)
        self.combo_sheet.addItem("Own values", None)
        self.combo_sheet.setToolTip(
            "Fills in thickness, Rayleigh length and waist of the light sheet. "
            "The adapter's values come from a ray trace, not from a "
            "measurement. Choose 'Simulation' for simulated scans.")
        self._basics.form.addRow("Light sheet:", self.combo_sheet)
        self.spin_sheet_fwhm = QDoubleSpinBox()
        self.spin_sheet_fwhm.setRange(0.0, 1000.0)
        self.spin_sheet_fwhm.setDecimals(1)
        self.spin_sheet_fwhm.setSuffix(" µm")
        self.spin_sheet_fwhm.setToolTip(
            "Thickness of the light sheet at its thinnest point (full width at "
            "half maximum).")
        self._basics.form.addRow("Sheet FWHM:", self.spin_sheet_fwhm)
        self.lbl_sheet_px = label("", "hint")
        self._basics.form.addRow("", self.lbl_sheet_px)
        self.spin_fusion_iter = QSpinBox()
        self.spin_fusion_iter.setRange(1, 200)
        self.spin_fusion_iter.setValue(15)
        self.spin_fusion_iter.setToolTip(
            "Richardson-Lucy passes, each over 8 subsets of the angles. "
            "15 is a good default; 25-40 is a little sharper in simulation "
            "(correlation 0.858 -> 0.871) at 2-3x the time, e.g. overnight.")
        self._basics.form.addRow("Passes:", self.spin_fusion_iter)
        self.combo_device = QComboBox()
        self.combo_device.addItem("GPU", "gpu")
        self.combo_device.addItem("CPU", "cpu")
        gpu = gpu_name()
        if gpu:
            self.combo_device.setItemText(0, f"GPU ({gpu})")
            self.combo_device.setToolTip(
                "Where the multi-view fusion runs. The result is the same. "
                "The GPU is faster on large images (6 times at 640 pixels "
                "width); on small ones there is little difference.")
        else:
            self.combo_device.model().item(0).setEnabled(False)
            self.combo_device.setCurrentIndex(1)
            self.combo_device.setToolTip(
                "No usable CUDA GPU (or CuPy not installed): the fusion runs on "
                "the CPU. The result is the same, it takes longer.")
        self._basics.form.addRow("Run on:", self.combo_device)
        form.addRow(self._basics)

        self.details = FusionDetails()
        self.details_card = Collapsible("Fusion details", self.details)
        self._own_sheet = None  # the choice a simulated scan has replaced
        self._own_pixel = 0.0  # what was typed, while another one is shown
        self._scan_pixel = None  # (um, objective) that came with the scan
        self._filling = False  # the pixel size is changing, but not by hand
        self.spin_pixel.valueChanged.connect(self._pixel_typed)
        self.combo_sheet.currentIndexChanged.connect(self._sheet_chosen)
        for spin in (self.spin_sheet_fwhm, self.details.spin_rayleigh, self.details.spin_waist):
            spin.valueChanged.connect(self._sheet_edited)
        for spin in (self.spin_sheet_fwhm, self.spin_pixel):
            spin.valueChanged.connect(self._show_pixels)
        self._sheet_chosen()
        self.combo_method.currentIndexChanged.connect(self._method_changed)
        self._method_changed()

    def _method_changed(self, *_):
        fusion = self.combo_method.currentData() == "fusion"
        self._basics.setVisible(fusion)
        self.details_card.setVisible(fusion)

    def _sheet_chosen(self, *_):
        """Fill in the chosen light sheet."""
        chosen = next((s for s in SHEETS if s[0] == self.combo_sheet.currentData()), None)
        if chosen is None:
            return
        _name, shape, pixel = chosen
        spins = (self.spin_sheet_fwhm, self.details.spin_rayleigh, self.details.spin_waist)
        for spin, value in zip(spins, shape):
            spin.blockSignals(True)  # not an edit of the user's
            spin.setValue(value)
            spin.blockSignals(False)
        self._fill_pixel(pixel)
        self._show_pixels()

    def _fill_pixel(self, simulated: Optional[float] = None):
        """The simulation's pixel size, else the scan's, else the typed one."""
        self.spin_pixel.setEnabled(simulated is None)
        value, source = self._own_pixel, ""
        if simulated is not None:
            value = simulated
        elif self._scan_pixel is not None:
            value = self._scan_pixel[0]
            source = f"measured, from the scan ({self._scan_pixel[1]})"
        self._filling = True
        self.spin_pixel.setValue(value)
        self._filling = False
        self.lbl_pixel_from.setText(source)
        self.lbl_pixel_from.setVisible(bool(source))

    def _pixel_typed(self, value):
        if not self._filling:  # typed: counts more than what came with the scan
            self._own_pixel, self._scan_pixel = value, None
            self.lbl_pixel_from.setVisible(False)

    def follow_scan(self, light_sheet: Optional[str], pixel_um: Optional[float] = None,
                    objective: Optional[str] = None):
        """Use the pixel size measured for the scan and a simulated scan's own
        light sheet; give the user's own back for scans without them."""
        self._scan_pixel = (pixel_um, objective or "objective unknown") if pixel_um else None
        if not (self.combo_sheet.currentData() or "").startswith("Simulation"):
            self._fill_pixel()
        if light_sheet:
            if self._own_sheet is None:
                self._own_sheet = self.combo_sheet.currentIndex()
            self.combo_sheet.setCurrentIndex(self.combo_sheet.findData(light_sheet))
        elif self._own_sheet is not None:
            if (self.combo_sheet.currentData() or "").startswith("Simulation"):
                self.combo_sheet.setCurrentIndex(self._own_sheet)
            self._own_sheet = None

    def _sheet_edited(self, *_):
        self.combo_sheet.setCurrentIndex(self.combo_sheet.count() - 1)
        self.spin_pixel.setEnabled(True)

    def _show_pixels(self, *_):
        pixel = self.spin_pixel.value()
        self.lbl_sheet_px.setText(
            f"= {self.spin_sheet_fwhm.value() / pixel:.1f} px" if pixel > 0
            else "Enter the pixel size first.")

    @property
    def pixel_um(self) -> float:
        return self.spin_pixel.value()

    def problem(self, image_width: int) -> Optional[str]:
        """What keeps the fusion from making sense for such images, or None."""
        if self.combo_method.currentData() != "fusion":
            return None
        if self.pixel_um <= 0:
            return ("Enter the pixel size under Method: camera pixel x binning / "
                    "magnification. For simulated scans choose 'Simulation' as light sheet.")
        thick = self.spin_sheet_fwhm.value() / self.pixel_um
        if thick > image_width / 3:
            return (f"The light sheet would be {thick:.0f} px thick in images {image_width} px "
                    "wide. Check pixel size and light sheet under Method; for simulated scans "
                    "choose 'Simulation'.")
        return None

    def fusion(self) -> Optional[FusionSettings]:
        """The fusion's settings; None = direct reconstruction."""
        if self.combo_method.currentData() != "fusion":
            return None
        more = self.details
        return FusionSettings(
            sheet_fwhm_px=self.spin_sheet_fwhm.value() / self.pixel_um,
            iterations=self.spin_fusion_iter.value(),
            smoothing=more.spin_fusion_tv.value(),
            regularizer=more.combo_reg.currentData(),
            accelerate=more.chk_fusion_accel.isChecked(),
            background=more.chk_background.isChecked(),
            register_views=more.chk_register.isChecked(),
            device=self.combo_device.currentData(),
            optics=more.optics(self.pixel_um),
        )
