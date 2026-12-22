"""Reconstruction method and the settings of the multi-view fusion."""

from typing import Optional

from qtpy.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QSpinBox,
)

from .._reconstruction import FusionSettings, Optics, gpu_name
from .style import Collapsible, FormWidget, label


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
        self.spin_det_blur.setRange(0.0, 10.0)
        self.spin_det_blur.setDecimals(2)
        self.spin_det_blur.setSingleStep(0.25)
        self.spin_det_blur.setValue(0.0)
        self.spin_det_blur.setSuffix(" px")
        self.spin_det_blur.setToolTip(
            "In-focus blur of the objective (Gaussian sigma) in detector pixels: "
            "about 0.21 * wavelength / NA divided by the pixel size in the "
            "sample. 0 = not modelled. GPU only.")

        self.spin_det_na = QDoubleSpinBox()
        self.spin_det_na.setRange(0.0, 1.0)
        self.spin_det_na.setDecimals(3)
        self.spin_det_na.setSingleStep(0.01)
        self.spin_det_na.setValue(0.0)
        self.spin_det_na.setToolTip(
            "NA of the objective. Sheet parts away from the focal plane are "
            "blurred more (defocus); the fusion takes that out. 0 = not "
            "modelled. GPU only.")

        self.spin_rayleigh = QDoubleSpinBox()
        self.spin_rayleigh.setRange(0.0, 100000.0)
        self.spin_rayleigh.setDecimals(0)
        self.spin_rayleigh.setValue(0.0)
        self.spin_rayleigh.setSuffix(" px")
        self.spin_rayleigh.setToolTip(
            "Sheet shape measured with beads: distance from the thinnest point "
            "at which the sheet is 1.41x thicker (Rayleigh length), in "
            "detector pixels. 0 = same thickness everywhere.")

        self.spin_waist = QDoubleSpinBox()
        self.spin_waist.setRange(-100000.0, 100000.0)
        self.spin_waist.setDecimals(0)
        self.spin_waist.setValue(0.0)
        self.spin_waist.setSuffix(" px")
        self.spin_waist.setToolTip(
            "Where the sheet is thinnest, in detector pixels from the rotation "
            "axis along the image rows (positive = right).")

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
        self.spin_atten.setSuffix(" /100 px")
        self.spin_atten.setToolTip(
            "Light lost in the tissue, per 100 detector pixels of path "
            "(1 = the light drops to 37 % over 100 px). Both the sheet going in "
            "and the fluorescence going out are corrected. 0 = off. GPU only.")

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

        #: What the CPU version of the fusion does not have.
        self._gpu_only = [self.spin_det_blur, self.spin_det_na, self.spin_atten,
                          self.chk_sheet_high, self.chk_cam_flip, self.chk_atten_auto,
                          self.chk_register, self.spin_rayleigh, self.spin_waist,
                          self.combo_reg]

        self._on_gpu = True
        self.chk_atten_auto.toggled.connect(lambda *_: self.set_device(self._on_gpu))

    def set_device(self, on_gpu: bool):
        """Grey out the parts of the image model only the GPU has."""
        self._on_gpu = on_gpu
        for w in self._gpu_only:
            w.setEnabled(on_gpu)
        # An estimated value replaces the typed one and its geometry.
        manual = on_gpu and not self.chk_atten_auto.isChecked()
        for w in (self.spin_atten, self.chk_sheet_high, self.chk_cam_flip):
            w.setEnabled(manual)
        if not on_gpu:
            self.combo_reg.setCurrentIndex(0)

    def optics(self) -> Optics:
        return Optics(
            det_blur_px=self.spin_det_blur.value(),
            det_na=self.spin_det_na.value(),
            attenuation=("auto" if self.chk_atten_auto.isChecked()
                         else self.spin_atten.value() / 100.0),
            sheet_from_high=self.chk_sheet_high.isChecked(),
            camera_flip=self.chk_cam_flip.isChecked(),
            sheet_rayleigh=self.spin_rayleigh.value(),
            sheet_waist=self.spin_waist.value(),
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
        self.spin_sheet_fwhm = QDoubleSpinBox()
        self.spin_sheet_fwhm.setRange(0.0, 500.0)
        self.spin_sheet_fwhm.setDecimals(1)
        self.spin_sheet_fwhm.setValue(10.0)
        self.spin_sheet_fwhm.setSuffix(" px")
        self.spin_sheet_fwhm.setToolTip(
            "Light-sheet thickness (FWHM) in camera pixels at full resolution: "
            "sheet thickness in um / pixel size in the sample in um. "
            "Used by multi-view fusion only.")
        self._basics.form.addRow("Sheet FWHM:", self.spin_sheet_fwhm)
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
                "Where the multi-view fusion runs. GPU: about 7 times faster "
                "and models objective blur, tissue attenuation, sheet shape, "
                "view refinement and Hessian smoothing. CPU: sheet thickness, "
                "background and TV smoothing only.")
        else:
            self.combo_device.model().item(0).setEnabled(False)
            self.combo_device.setCurrentIndex(1)
            self.combo_device.setToolTip(
                "No usable CUDA GPU (or CuPy not installed): the fusion runs on "
                "the CPU, without the GPU-only parts of the model.")
        self._basics.form.addRow("Run on:", self.combo_device)
        form.addRow(self._basics)

        self.details = FusionDetails()
        self.details_card = Collapsible("Fusion details", self.details)
        self.combo_method.currentIndexChanged.connect(self._method_changed)
        self.combo_device.currentIndexChanged.connect(self._device_changed)
        self._method_changed()
        self._device_changed()

    def _method_changed(self, *_):
        fusion = self.combo_method.currentData() == "fusion"
        self._basics.setVisible(fusion)
        self.details_card.setVisible(fusion)

    def _device_changed(self, *_):
        self.details.set_device(self.combo_device.currentData() == "gpu")

    def fusion(self) -> Optional[FusionSettings]:
        """The fusion's settings; None = direct reconstruction."""
        if self.combo_method.currentData() != "fusion":
            return None
        more = self.details
        return FusionSettings(
            sheet_fwhm_px=self.spin_sheet_fwhm.value(),
            iterations=self.spin_fusion_iter.value(),
            smoothing=more.spin_fusion_tv.value(),
            regularizer=more.combo_reg.currentData(),
            accelerate=more.chk_fusion_accel.isChecked(),
            background=more.chk_background.isChecked(),
            register_views=more.chk_register.isChecked(),
            device=self.combo_device.currentData(),
            optics=more.optics(),
        )
