"""
napari widget for LSFT reconstruction.

Provides a Qt-based GUI for loading rotational light-sheet data,
configuring reconstruction parameters, and visualizing the result.
"""

import re
import time
import traceback
from pathlib import Path
from typing import Optional

import napari
import numpy as np
from napari.layers import Image
from napari.utils.notifications import show_info
from qtpy.QtCore import QThread, QTimer, Signal
from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSpinBox,
    QWidget,
)

from ._reconstruction import (FusionSettings, Optics, display_limits,
                              estimate_rotation_axis, gpu_name, reconstruct_volume)
from ._panels.style import (Collapsible, build_panel, button, finish_panel, form_widget,
                     label)
from ._panels.tooltips import slow_tooltips


# ---------------------------------------------------------------------------
# Background worker thread
# ---------------------------------------------------------------------------

class ReconstructionWorker(QThread):
    """Run reconstruction in a background thread."""

    progress = Signal(int, int, str)  # current, total, step
    finished = Signal(np.ndarray)
    error = Signal(str)

    def __init__(self, data, params):
        super().__init__()
        self.data = data
        self.params = params

    def run(self):
        try:
            volume = reconstruct_volume(
                self.data,
                progress_callback=self._on_progress,
                **self.params,
            )
            self.finished.emit(volume)
        except Exception as e:
            self.error.emit(f"{e}\n{traceback.format_exc()}")

    def _on_progress(self, current, total, stage=""):
        self.progress.emit(int(current), int(total), str(stage))


# ---------------------------------------------------------------------------
# Main widget
# ---------------------------------------------------------------------------

class LSFTReconstructionWidget(QWidget):
    """
    napari widget for Light Sheet Fluorescence Tomography reconstruction.

    Reconstructs 3D volumes from rotational light-sheet data using
    polar-to-Cartesian interpolation.
    """

    def __init__(self, napari_viewer: napari.Viewer):
        super().__init__()
        self.viewer = napari_viewer
        self._worker: Optional[ReconstructionWorker] = None
        self._init_ui()
        slow_tooltips(self)

    def _init_ui(self):
        content, layout, footer = build_panel(self)

        layout.addWidget(label("LSFT Reconstruction", "title"))
        layout.addWidget(label("3D volume from a rotational light-sheet scan", "hint"))

        # ---- Data ----
        grp_data = QGroupBox("Data")
        form_data = QFormLayout()
        grp_data.setLayout(form_data)

        self.combo_layer = QComboBox()
        self.lbl_data = label("", "hint")
        self.combo_layer.currentIndexChanged.connect(self._update_data_info)
        self._refresh_layers()
        self.viewer.layers.events.inserted.connect(self._refresh_layers)
        self.viewer.layers.events.removed.connect(self._refresh_layers)
        row = QHBoxLayout()
        row.addWidget(self.combo_layer, 1)
        row.addWidget(button("Open...", self._load_file))
        form_data.addRow("Raw stack:", row)
        form_data.addRow(self.lbl_data)
        layout.addWidget(grp_data)

        # ---- Method: what most runs need ----
        grp_method = QGroupBox("Method")
        form_method = QFormLayout()
        grp_method.setLayout(form_method)
        layout.addWidget(grp_method)

        # The rest is folded away, one card per topic.
        w_axis, form_axis = form_widget()
        w_fusion, form_fusion = form_widget()
        w_output, form_output = form_widget()
        w_basic, form_basic = form_widget()
        form_basic.setContentsMargins(0, 0, 0, 0)

        self.spin_angle_start = QDoubleSpinBox()
        self.spin_angle_start.setRange(-360, 360)
        self.spin_angle_start.setValue(0.0)
        self.spin_angle_start.setSuffix("°")

        self.spin_angle_stop = QDoubleSpinBox()
        self.spin_angle_stop.setRange(0, 720)
        self.spin_angle_stop.setValue(360.0)
        self.spin_angle_stop.setSuffix("°")
        row = QHBoxLayout()
        row.addWidget(self.spin_angle_start, 1)
        row.addWidget(QLabel("to"))
        row.addWidget(self.spin_angle_stop, 1)
        form_data.addRow("Angles:", row)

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

        self.chk_auto_center = QCheckBox("Auto-detect axis position and tilt")
        self.chk_auto_center.setChecked(True)
        self.chk_auto_center.setToolTip(
            "Compares frames 180 deg apart (mirror images about the axis) band "
            "by band along the capillary: gives the axis position to a "
            "fraction of a pixel and its tilt. A full 360 deg scan has many "
            "such pairs; a 180 deg scan has one (first and last frame).")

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
            "Against laser drift and bleaching: scales each frame so the sample along the rotation axis -- the "
            "same in every frame -- is equally bright. Skipped if there is "
            "too little signal on the axis.")

        self.combo_method = QComboBox()
        self.combo_method.addItem("Direct (fast)", "polar")
        self.combo_method.addItem("Multi-view fusion (sharper, slow)", "fusion")
        self.combo_method.setToolTip(
            "Direct maps every frame as an infinitely thin section. Fusion "
            "models the sheet thickness and combines all angles "
            "(Richardson-Lucy): detail finer than the sheet, minutes to hours "
            "per volume -- downsample first for a quick look.")

        self.spin_sheet_fwhm = QDoubleSpinBox()
        self.spin_sheet_fwhm.setRange(0.0, 500.0)
        self.spin_sheet_fwhm.setDecimals(1)
        self.spin_sheet_fwhm.setValue(10.0)
        self.spin_sheet_fwhm.setSuffix(" px")
        self.spin_sheet_fwhm.setToolTip(
            "Light-sheet thickness (FWHM) in camera pixels at full resolution: "
            "sheet thickness in um / pixel size in the sample in um. "
            "Used by multi-view fusion only.")

        self.spin_fusion_iter = QSpinBox()
        self.spin_fusion_iter.setRange(1, 200)
        self.spin_fusion_iter.setValue(15)
        self.spin_fusion_iter.setToolTip(
            "Richardson-Lucy passes, each over 8 subsets of the angles. "
            "15 is a good default; 25-40 is a little sharper in simulation "
            "(correlation 0.858 -> 0.871) at 2-3x the time, e.g. overnight.")

        self.spin_fusion_tv = QDoubleSpinBox()
        self.spin_fusion_tv.setRange(0.0, 0.1)
        self.spin_fusion_tv.setDecimals(3)
        self.spin_fusion_tv.setSingleStep(0.002)
        self.spin_fusion_tv.setValue(0.006)
        self.spin_fusion_tv.setToolTip(
            "Edge-preserving smoothing (total variation). Keeps noise from "
            "growing over many passes while edges stay sharp. 0 = off; "
            "0.004-0.01 worked best in simulation; too high flattens detail.")

        self.chk_fusion_accel = QCheckBox("Accelerate")
        self.chk_fusion_accel.setChecked(False)
        self.chk_fusion_accel.setToolTip(
            "Extrapolates along the last update (Biggs-Andrews): faster, but "
            "grainier in the simulation. Off by default.")

        self.combo_device = QComboBox()
        self.combo_device.addItem("GPU", "gpu")
        self.combo_device.addItem("CPU", "cpu")
        self._gpu_name = gpu_name()
        if self._gpu_name:
            self.combo_device.setItemText(0, f"GPU ({self._gpu_name})")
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

        # Detection optics and tissue loss in the fusion model (GPU only).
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

        self.chk_atten_auto = QCheckBox("Estimate attenuation from the data")
        self.chk_atten_auto.setToolTip(
            "Finds the tissue attenuation and its geometry with short test "
            "fusions on the brightest part of the sample (a few minutes on "
            "full-size data). Needs the background model to be reliable.")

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

        self.combo_reg = QComboBox()
        self.combo_reg.addItem("Sharp edges (TV)", "tv")
        self.combo_reg.addItem("Soft gradients (Hessian)", "hessian")
        self.combo_reg.setToolTip(
            "Smoothing type. TV kept cells sharpest in simulation; Hessian "
            "avoids staircase edges but blurred small cells there.")

        self.chk_reverse = QCheckBox("Reverse rotation direction")
        self.chk_reverse.setChecked(False)
        self.chk_reverse.setToolTip(
            "If the stage turns the other way than assumed, the volume comes "
            "out mirrored. Check once with an asymmetric sample.")

        self._gpu_only = [self.spin_det_blur, self.spin_det_na, self.spin_atten,
                          self.chk_sheet_high, self.chk_cam_flip, self.chk_atten_auto,
                          self.chk_register, self.spin_rayleigh, self.spin_waist,
                          self.combo_reg]

        # ---- Method card ----
        form_method.addRow("Method:", self.combo_method)
        form_basic.addRow("Sheet FWHM:", self.spin_sheet_fwhm)
        form_basic.addRow("Passes:", self.spin_fusion_iter)
        form_basic.addRow("Run on:", self.combo_device)
        form_method.addRow(w_basic)

        # ---- Rotation axis and corrections ----
        self.btn_estimate_cor = button("Measure now", self._estimate_cor)
        self.btn_estimate_cor.setToolTip(
            "Finds the axis position and tilt in the selected stack and "
            "enters them here.")
        form_axis.addRow(self.chk_auto_center)
        form_axis.addRow("Axis offset:", self.spin_center_offset)
        form_axis.addRow("Axis tilt:", self.spin_axis_tilt)
        form_axis.addRow("", self.btn_estimate_cor)
        form_axis.addRow(self.chk_wobble)
        form_axis.addRow(self.chk_normalize)
        form_axis.addRow(self.chk_reverse)
        layout.addWidget(Collapsible("Rotation axis and corrections", w_axis))

        # ---- Fusion model ----
        form_fusion.addRow(self.chk_background)
        form_fusion.addRow(self.chk_register)
        form_fusion.addRow("Smoothing:", self.spin_fusion_tv)
        form_fusion.addRow("Smoothing type:", self.combo_reg)
        form_fusion.addRow(self.chk_fusion_accel)
        form_fusion.addRow(label("Optics", "heading"))
        form_fusion.addRow("Objective blur:", self.spin_det_blur)
        form_fusion.addRow("Objective NA:", self.spin_det_na)
        form_fusion.addRow("Rayleigh length:", self.spin_rayleigh)
        form_fusion.addRow("Sheet waist:", self.spin_waist)
        form_fusion.addRow(label("Light lost in the tissue", "heading"))
        form_fusion.addRow(self.chk_atten_auto)
        form_fusion.addRow("Attenuation:", self.spin_atten)
        form_fusion.addRow(self.chk_sheet_high)
        form_fusion.addRow(self.chk_cam_flip)
        self.card_fusion = Collapsible("Fusion details", w_fusion)
        layout.addWidget(self.card_fusion)

        self._fusion_basic = w_basic
        self.combo_method.currentIndexChanged.connect(self._update_method_controls)
        self.combo_device.currentIndexChanged.connect(self._update_device_controls)
        self.chk_auto_center.toggled.connect(self._update_method_controls)
        self.chk_atten_auto.toggled.connect(self._update_device_controls)
        self._update_method_controls()
        self._update_device_controls()

        # ---- Output ----
        self.spin_output_size = QSpinBox()
        # 0 = auto (the detector width). The range used to start at 32, so
        # "auto" could never be chosen and every slice came out 32 x 32.
        self.spin_output_size.setRange(0, 4096)
        self.spin_output_size.setSpecialValueText("auto")
        self.spin_output_size.setValue(0)
        self.spin_output_size.setSpecialValueText("auto")
        form_output.addRow("Output size:", self.spin_output_size)

        self.spin_downsample = QDoubleSpinBox()
        self.spin_downsample.setRange(0.05, 1.0)
        self.spin_downsample.setValue(1.0)
        self.spin_downsample.setSingleStep(0.1)
        form_output.addRow("Downsample:", self.spin_downsample)

        self.combo_interp = QComboBox()
        self.combo_interp.addItems(["Linear (1)", "Cubic (3)"])
        self.combo_interp.setCurrentIndex(1)
        form_output.addRow("Interpolation:", self.combo_interp)

        self.spin_workers = QSpinBox()
        self.spin_workers.setRange(1, 32)
        self.spin_workers.setValue(4)
        form_output.addRow("Threads:", self.spin_workers)

        self.spin_pre_sigma = QDoubleSpinBox()
        self.spin_pre_sigma.setRange(0, 10)
        self.spin_pre_sigma.setValue(0.0)
        self.spin_pre_sigma.setSingleStep(0.5)
        form_output.addRow("Blur before (σ):", self.spin_pre_sigma)

        self.spin_post_sigma = QDoubleSpinBox()
        self.spin_post_sigma.setRange(0, 10)
        self.spin_post_sigma.setValue(0.0)
        self.spin_post_sigma.setSingleStep(0.5)
        form_output.addRow("Blur after (σ):", self.spin_post_sigma)

        layout.addWidget(Collapsible("Output and filters", w_output))

        # ---- Export ----
        grp_export = QGroupBox("Save the volume")
        hbox_export = QHBoxLayout()
        grp_export.setLayout(hbox_export)
        for text, fmt in (("TIFF", "tiff"), ("HDF5", "hdf5"), ("Zarr", "zarr")):
            hbox_export.addWidget(button(text, lambda _=False, f=fmt: self._save_volume(f)))
        layout.addWidget(grp_export)
        layout.addStretch()

        # ---- Footer: always in reach ----
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setFormat("%p %")
        footer.addWidget(self.progress_bar)
        self.progress_label = QLabel("")
        self.progress_label.setWordWrap(True)
        self.progress_label.setVisible(False)
        footer.addWidget(self.progress_label)
        # Ticks once a second so the elapsed time moves even during a long
        # pass that reports nothing.
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(1000)
        self._progress_timer.timeout.connect(self._update_progress_label)

        self.btn_reconstruct = button("Reconstruct", self._start_reconstruction, "primary")
        footer.addWidget(self.btn_reconstruct)
        finish_panel(content)

    # ---- Layer management ----

    def _refresh_layers(self, *_args):
        current = self.combo_layer.currentText()
        self.combo_layer.clear()
        for layer in self.viewer.layers:
            if isinstance(layer, Image) and layer.data.ndim >= 3:
                self.combo_layer.addItem(layer.name)
        idx = self.combo_layer.findText(current)
        if idx >= 0:
            self.combo_layer.setCurrentIndex(idx)
        self._update_data_info()

    def _update_data_info(self, *_):
        """What the chosen layer holds, so a wrong one is noticed early."""
        name = self.combo_layer.currentText()
        if name and name in self.viewer.layers:
            shape = self.viewer.layers[name].data.shape
            self.lbl_data.setText(
                f"{shape[0]} frames of {' x '.join(str(n) for n in shape[1:])} px")
        else:
            self.lbl_data.setText("Open a raw stack or acquire one in the control panel.")

    def _get_input_data(self) -> Optional[np.ndarray]:
        name = self.combo_layer.currentText()
        if not name:
            show_info("No input layer selected.")
            return None
        layer = self.viewer.layers[name]
        data = np.asarray(layer.data, dtype=np.float32)
        if data.ndim < 3:
            show_info("Input must be a 3D stack (angles, X, Y).")
            return None
        return data

    # ---- File loading ----

    def _load_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open rotational light-sheet data",
            "",
            "All supported (*.tif *.tiff *.h5 *.hdf5 *.zarr);;"
            "TIFF (*.tif *.tiff);;"
            "HDF5 (*.h5 *.hdf5);;"
            "Zarr (*.zarr)",
        )
        if path:
            self.viewer.open(path, plugin="napari-lsft")

    # ---- Center of rotation ----

    def _estimate_cor(self):
        data = self._get_input_data()
        if data is None:
            return
        ax = estimate_rotation_axis(data, self.spin_angle_start.value(),
                                    self.spin_angle_stop.value())
        self.spin_center_offset.setValue(ax["offset"])
        self.spin_axis_tilt.setValue(ax["tilt"])
        show_info(f"Axis offset {ax['offset']:+.2f} px, tilt "
                  f"{ax['tilt']:+.4f} px/row ({ax['method']})"
                  + (f" - {ax['warning']}" if ax["warning"] else ""))

    # ---- Reconstruction ----

    def _start_reconstruction(self):
        if self._worker is not None and self._worker.isRunning():
            show_info("Reconstruction already running.")
            return

        data = self._get_input_data()
        if data is None:
            return

        interp_order = 1 if self.combo_interp.currentIndex() == 0 else 3
        output_size = self.spin_output_size.value()
        if output_size == 0:
            output_size = None  # auto

        params = dict(
            angle_start=self.spin_angle_start.value(),
            angle_stop=self.spin_angle_stop.value(),
            center_offset=self.spin_center_offset.value(),
            auto_center=self.chk_auto_center.isChecked(),
            output_size=output_size,
            downsample=self.spin_downsample.value(),
            interpolation_order=interp_order,
            pre_filter_sigma=self.spin_pre_sigma.value(),
            post_filter_sigma=self.spin_post_sigma.value(),
            n_workers=self.spin_workers.value(),
            axis_tilt=self.spin_axis_tilt.value(),
            correct_wobble=self.chk_wobble.isChecked(),
            normalize=self.chk_normalize.isChecked(),
            reverse_rotation=self.chk_reverse.isChecked(),
            fusion=(self._fusion_settings()
                    if self.combo_method.currentData() == "fusion" else None),
        )
        self._recon_info = {}
        params["info"] = self._recon_info

        self._start_progress()
        self.btn_reconstruct.setEnabled(False)

        self._worker = ReconstructionWorker(data, params)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _fusion_settings(self) -> FusionSettings:
        return FusionSettings(
            sheet_fwhm_px=self.spin_sheet_fwhm.value(),
            iterations=self.spin_fusion_iter.value(),
            smoothing=self.spin_fusion_tv.value(),
            regularizer=self.combo_reg.currentData(),
            accelerate=self.chk_fusion_accel.isChecked(),
            background=self.chk_background.isChecked(),
            register_views=self.chk_register.isChecked(),
            device=self.combo_device.currentData(),
            optics=Optics(
                det_blur_px=self.spin_det_blur.value(),
                det_na=self.spin_det_na.value(),
                attenuation=("auto" if self.chk_atten_auto.isChecked()
                             else self.spin_atten.value() / 100.0),
                sheet_from_high=self.chk_sheet_high.isChecked(),
                camera_flip=self.chk_cam_flip.isChecked(),
                sheet_rayleigh=self.spin_rayleigh.value(),
                sheet_waist=self.spin_waist.value(),
            ),
        )

    def _update_method_controls(self, *_):
        """Show the fusion's settings only when it is chosen."""
        fusion = self.combo_method.currentData() == "fusion"
        self._fusion_basic.setVisible(fusion)
        self.card_fusion.setVisible(fusion)
        manual = not self.chk_auto_center.isChecked()
        self.spin_center_offset.setEnabled(manual)
        self.spin_axis_tilt.setEnabled(manual)

    def _update_device_controls(self, *_):
        """Grey out the parts of the fusion model only the GPU path has."""
        on_gpu = self.combo_device.currentData() == "gpu"
        for w in self._gpu_only:
            w.setEnabled(on_gpu)
        # An estimated value replaces the typed one and its geometry.
        manual = on_gpu and not self.chk_atten_auto.isChecked()
        for w in (self.spin_atten, self.chk_sheet_high, self.chk_cam_flip):
            w.setEnabled(manual)
        if not on_gpu:
            self.combo_reg.setCurrentIndex(0)

    @staticmethod
    def _fmt_time(sec):
        sec = int(round(sec))
        if sec >= 3600:
            return f"{sec // 3600} h {sec % 3600 // 60:02d} min"
        if sec >= 60:
            return f"{sec // 60} min {sec % 60:02d} s"
        return f"{sec} s"

    def _start_progress(self):
        self._t_start = time.monotonic()
        self._stage = "Starting"
        self._stage_name = ""
        self._stage_t0 = self._t_start
        self._remaining = None
        self.progress_bar.setMaximum(1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.progress_label.setVisible(True)
        self._update_progress_label()
        self._progress_timer.start()

    def _stop_progress(self):
        self._progress_timer.stop()
        self.progress_bar.setVisible(False)
        self.progress_label.setVisible(False)

    def _on_progress(self, current, total, stage=""):
        if total <= 0:
            return
        self.progress_bar.setMaximum(1000)
        self.progress_bar.setValue(int(round(1000 * current / total)))
        now = time.monotonic()
        if stage:
            self._stage = stage
        name = self._stage.split(":")[0]
        if name != self._stage_name:
            # New step: time it from here.
            self._stage_name, self._stage_t0 = name, now
            self._remaining = None
        m = re.search(r"(\d+)/(\d+)$", stage)
        if m:
            cur, tot = int(m.group(1)), int(m.group(2))
            dt = now - self._stage_t0
            if cur > 0 and dt > 2:
                self._remaining = dt * (tot - cur) / cur
                self._remaining_at = now
        self._update_progress_label()

    def _update_progress_label(self):
        now = time.monotonic()
        text = f"{self._stage} \u2014 {self._fmt_time(now - self._t_start)} elapsed"
        if self._remaining is not None:
            left = max(self._remaining - (now - self._remaining_at), 0)
            last = self._stage_name.startswith(("Multi-view fusion", "Direct reconstruction,"))
            text += (f", about {self._fmt_time(left)} left" if last
                     else f", this step about {self._fmt_time(left)} more")
        self.progress_label.setText(text)

    def _on_finished(self, volume):
        took = time.monotonic() - self._t_start
        self._stop_progress()
        self.btn_reconstruct.setEnabled(True)

        # Add to viewer as 3D volume
        layer = self.viewer.add_image(
            volume,
            name="LSFT Reconstruction",
            rendering="mip",
            colormap="magma",
            contrast_limits=display_limits(volume),
        )
        layer.contrast_limits_range = (0, 1)  # the slider's full travel

        # Switch to 3D view
        if self.viewer.dims.ndisplay != 3:
            self.viewer.dims.ndisplay = 3

        info = getattr(self, "_recon_info", {}) or {}
        extra = ""
        if "axis_offset_px" in info:
            extra = (f"; axis {info['axis_offset_px']:+.2f} px, tilt "
                     f"{info['axis_tilt_px_per_row']:+.4f} px/row")
        if info.get("axis_warning"):
            extra += f" - {info['axis_warning']}"
        if info.get("method"):
            extra += f"; {info['method']}"
        if info.get("device"):
            extra += f" on {info['device']}"
        if isinstance(info.get("attenuation"), dict):
            at = info["attenuation"]
            extra += f"; attenuation estimated {at['mu'] * 100:.2f}/100 px"
        if info.get("wobble"):
            extra += f"; {info['wobble']}"
        if info.get("normalize"):
            extra += f"; {info['normalize']}"
        extra += f"; took {self._fmt_time(took)}"
        show_info(
            f"Reconstruction complete: {volume.shape} "
            f"(X={volume.shape[0]}, Y={volume.shape[1]}, Z={volume.shape[2]})"
            + extra
        )

    def _on_error(self, msg):
        self._stop_progress()
        self.btn_reconstruct.setEnabled(True)
        show_info(f"Reconstruction error: {msg}")

    # ---- Export ----

    def _save_volume(self, fmt: str):
        # Find the reconstruction layer
        recon_layer = None
        for layer in self.viewer.layers:
            if "LSFT" in layer.name or "Reconstruction" in layer.name:
                recon_layer = layer
                break

        if recon_layer is None:
            show_info("No reconstruction found. Run reconstruction first.")
            return

        if fmt == "tiff":
            path, _ = QFileDialog.getSaveFileName(
                self, "Save TIFF", "", "TIFF (*.tif *.tiff)"
            )
            if path:
                import tifffile
                tifffile.imwrite(
                    path,
                    recon_layer.data.astype(np.float32),
                    imagej=True,
                    metadata={"spacing": 1, "unit": "um", "axes": "ZYX"},
                )
                show_info(f"Saved to {path}")

        elif fmt == "hdf5":
            path, _ = QFileDialog.getSaveFileName(
                self, "Save HDF5", "", "HDF5 (*.h5 *.hdf5)"
            )
            if path:
                import h5py
                with h5py.File(path, "w") as f:
                    f.create_dataset(
                        "reconstruction",
                        data=recon_layer.data.astype(np.float32),
                        compression="gzip",
                    )
                    f.attrs["description"] = "LSFT polar-to-Cartesian reconstruction"
                    f.attrs["shape_order"] = "X, Y_sample, Z_sample"
                show_info(f"Saved to {path}")

        elif fmt == "zarr":
            path, _ = QFileDialog.getSaveFileName(
                self, "Save Zarr", "", "Zarr (*.zarr)"
            )
            if path:
                from ._writer import write_zarr
                write_zarr(path, recon_layer.data, {})
                show_info(f"Saved to {path}")
