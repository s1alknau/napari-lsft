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
from qtpy.QtCore import QThread, QTimer, Signal, Qt
from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ._reconstruction import estimate_rotation_axis, gpu_name, reconstruct_volume
from ._tooltips import slow_tooltips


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
        # Everything sits in a scroll area: the panel is taller than most
        # screens, and without it the panel's minimum size is the sum of all
        # controls, so a floating panel cannot be made smaller.
        outer = QVBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        self.setLayout(outer)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        outer.addWidget(scroll)
        content = QWidget()
        layout = QVBoxLayout()
        content.setLayout(layout)
        scroll.setWidget(content)

        # ---- Title ----
        title = QLabel("<b>LSFT Reconstruction</b>")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)

        subtitle = QLabel(
            "<small>Polar → Cartesian reconstruction for<br>"
            "rotational light-sheet tomography</small>"
        )
        subtitle.setAlignment(Qt.AlignCenter)
        layout.addWidget(subtitle)

        # ---- Data source ----
        grp_data = QGroupBox("Data")
        form_data = QFormLayout()
        grp_data.setLayout(form_data)

        self.combo_layer = QComboBox()
        self._refresh_layers()
        self.viewer.layers.events.inserted.connect(self._refresh_layers)
        self.viewer.layers.events.removed.connect(self._refresh_layers)
        form_data.addRow("Input layer:", self.combo_layer)

        btn_load = QPushButton("Load file...")
        btn_load.clicked.connect(self._load_file)
        form_data.addRow(btn_load)

        layout.addWidget(grp_data)

        # ---- Geometry ----
        grp_geom = QGroupBox("Geometry")
        form_geom = QFormLayout()
        grp_geom.setLayout(form_geom)

        self.spin_angle_start = QDoubleSpinBox()
        self.spin_angle_start.setRange(-360, 360)
        self.spin_angle_start.setValue(0.0)
        self.spin_angle_start.setSuffix("°")
        form_geom.addRow("Angle start:", self.spin_angle_start)

        self.spin_angle_stop = QDoubleSpinBox()
        self.spin_angle_stop.setRange(0, 720)
        self.spin_angle_stop.setValue(360.0)
        self.spin_angle_stop.setSuffix("°")
        form_geom.addRow("Angle stop:", self.spin_angle_stop)

        self.spin_center_offset = QDoubleSpinBox()
        self.spin_center_offset.setRange(-500, 500)
        self.spin_center_offset.setValue(0.0)
        self.spin_center_offset.setDecimals(1)
        self.spin_center_offset.setSuffix(" px")
        form_geom.addRow("Center offset:", self.spin_center_offset)

        self.spin_axis_tilt = QDoubleSpinBox()
        self.spin_axis_tilt.setRange(-1.0, 1.0)
        self.spin_axis_tilt.setDecimals(4)
        self.spin_axis_tilt.setSingleStep(0.001)
        self.spin_axis_tilt.setValue(0.0)
        self.spin_axis_tilt.setSuffix(" px/row")
        self.spin_axis_tilt.setToolTip(
            "How far the axis moves sideways per detector row: the capillary "
            "is not parallel to the pixel columns. Used when auto-detect is off.")
        form_geom.addRow("Axis tilt:", self.spin_axis_tilt)

        self.chk_auto_center = QCheckBox("Auto-detect axis position and tilt")
        self.chk_auto_center.setChecked(True)
        self.chk_auto_center.setToolTip(
            "Compares frames 180 deg apart (mirror images about the axis) band "
            "by band along the capillary: gives the axis position to a "
            "fraction of a pixel and its tilt. A full 360 deg scan has many "
            "such pairs; a 180 deg scan has one (first and last frame).")
        form_geom.addRow(self.chk_auto_center)

        self.chk_wobble = QCheckBox("Correct wobble (sample moving against the axis)")
        self.chk_wobble.setChecked(True)
        self.chk_wobble.setToolTip(
            "Neighbouring frames show almost the same plane; under a perfect "
            "rotation nothing in it moves sideways between them. The sideways "
            "shift that is found anyway is the sample wobbling, and each frame "
            "is shifted back. Movement across the sheet cannot be corrected.")
        form_geom.addRow(self.chk_wobble)

        self.chk_normalize = QCheckBox("Even out frame brightness (laser drift, bleaching)")
        self.chk_normalize.setChecked(False)
        self.chk_normalize.setToolTip(
            "Scales each frame so the sample along the rotation axis -- the "
            "same in every frame -- is equally bright. Skipped if there is "
            "too little signal on the axis.")
        form_geom.addRow(self.chk_normalize)

        self.combo_method = QComboBox()
        self.combo_method.addItem("Direct (fast)", "polar")
        self.combo_method.addItem("Multi-view fusion (sharper, slow)", "fusion")
        self.combo_method.setToolTip(
            "Direct maps every frame as an infinitely thin section. Fusion "
            "models the sheet thickness and combines all angles "
            "(Richardson-Lucy): detail finer than the sheet, minutes to hours "
            "per volume -- downsample first for a quick look.")
        form_geom.addRow("Method:", self.combo_method)

        self.spin_sheet_fwhm = QDoubleSpinBox()
        self.spin_sheet_fwhm.setRange(0.0, 500.0)
        self.spin_sheet_fwhm.setDecimals(1)
        self.spin_sheet_fwhm.setValue(10.0)
        self.spin_sheet_fwhm.setSuffix(" px")
        self.spin_sheet_fwhm.setToolTip(
            "Light-sheet thickness (FWHM) in camera pixels at full resolution: "
            "sheet thickness in um / pixel size in the sample in um. "
            "Used by multi-view fusion only.")
        form_geom.addRow("Sheet FWHM:", self.spin_sheet_fwhm)

        self.spin_fusion_iter = QSpinBox()
        self.spin_fusion_iter.setRange(1, 200)
        self.spin_fusion_iter.setValue(15)
        self.spin_fusion_iter.setToolTip(
            "Richardson-Lucy passes, each over 8 subsets of the angles. "
            "15 is a good default; 25-40 is a little sharper in simulation "
            "(correlation 0.858 -> 0.871) at 2-3x the time, e.g. overnight.")
        form_geom.addRow("Fusion passes:", self.spin_fusion_iter)

        self.spin_fusion_tv = QDoubleSpinBox()
        self.spin_fusion_tv.setRange(0.0, 0.1)
        self.spin_fusion_tv.setDecimals(3)
        self.spin_fusion_tv.setSingleStep(0.002)
        self.spin_fusion_tv.setValue(0.006)
        self.spin_fusion_tv.setToolTip(
            "Edge-preserving smoothing (total variation). Keeps noise from "
            "growing over many passes while edges stay sharp. 0 = off; "
            "0.004-0.01 worked best in simulation; too high flattens detail.")
        form_geom.addRow("Fusion smoothing:", self.spin_fusion_tv)

        self.chk_fusion_accel = QCheckBox("Accelerate fusion")
        self.chk_fusion_accel.setChecked(False)
        self.chk_fusion_accel.setToolTip(
            "Extrapolates along the last update (Biggs-Andrews): faster, but "
            "grainier in the simulation. Off by default.")
        form_geom.addRow(self.chk_fusion_accel)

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
        form_geom.addRow("Fusion runs on:", self.combo_device)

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
        form_geom.addRow("Objective blur:", self.spin_det_blur)

        self.spin_det_na = QDoubleSpinBox()
        self.spin_det_na.setRange(0.0, 1.0)
        self.spin_det_na.setDecimals(3)
        self.spin_det_na.setSingleStep(0.01)
        self.spin_det_na.setValue(0.0)
        self.spin_det_na.setToolTip(
            "NA of the objective. Sheet parts away from the focal plane are "
            "blurred more (defocus); the fusion takes that out. 0 = not "
            "modelled. GPU only.")
        form_geom.addRow("Objective NA:", self.spin_det_na)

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
        form_geom.addRow("Tissue attenuation:", self.spin_atten)

        self.chk_sheet_high = QCheckBox("Sheet enters from the right of the image")
        self.chk_sheet_high.setToolTip("Geometry for the attenuation correction.")
        form_geom.addRow(self.chk_sheet_high)
        self.chk_cam_flip = QCheckBox("Camera on the other side (attenuation)")
        self.chk_cam_flip.setToolTip(
            "Geometry for the attenuation correction: toggle if the correction "
            "makes one side of the sample darker instead of evening it out.")
        form_geom.addRow(self.chk_cam_flip)

        self.chk_atten_auto = QCheckBox("Estimate attenuation from the data")
        self.chk_atten_auto.setToolTip(
            "Finds the tissue attenuation and its geometry with short test "
            "fusions on the brightest part of the sample (a few minutes on "
            "full-size data). Needs the background model to be reliable.")
        form_geom.addRow(self.chk_atten_auto)

        self.chk_background = QCheckBox("Remove camera offset and scattered light")
        self.chk_background.setChecked(True)
        self.chk_background.setToolTip(
            "Takes off the camera offset and models a smooth background per "
            "view (scattered light). In simulation the largest single gain.")
        form_geom.addRow(self.chk_background)

        self.chk_register = QCheckBox("Refine each view's position (wobble)")
        self.chk_register.setChecked(True)
        self.chk_register.setToolTip(
            "Re-aligns every view against the current estimate a few times "
            "during the fusion: corrects wobble and jitter. About 1.5x slower.")
        form_geom.addRow(self.chk_register)

        self.spin_rayleigh = QDoubleSpinBox()
        self.spin_rayleigh.setRange(0.0, 100000.0)
        self.spin_rayleigh.setDecimals(0)
        self.spin_rayleigh.setValue(0.0)
        self.spin_rayleigh.setSuffix(" px")
        self.spin_rayleigh.setToolTip(
            "Sheet shape measured with beads: distance from the thinnest point "
            "at which the sheet is 1.41x thicker (Rayleigh length), in "
            "detector pixels. 0 = same thickness everywhere.")
        form_geom.addRow("Sheet Rayleigh length:", self.spin_rayleigh)

        self.spin_waist = QDoubleSpinBox()
        self.spin_waist.setRange(-100000.0, 100000.0)
        self.spin_waist.setDecimals(0)
        self.spin_waist.setValue(0.0)
        self.spin_waist.setSuffix(" px")
        self.spin_waist.setToolTip(
            "Where the sheet is thinnest, in detector pixels from the rotation "
            "axis along the image rows (positive = right).")
        form_geom.addRow("Sheet waist position:", self.spin_waist)

        self.combo_reg = QComboBox()
        self.combo_reg.addItems(["tv", "hessian"])
        self.combo_reg.setToolTip(
            "Smoothing type. 'tv' kept cells sharpest in simulation; 'hessian' "
            "avoids staircase edges but blurred small cells there.")
        form_geom.addRow("Smoothing type:", self.combo_reg)

        self.chk_reverse = QCheckBox("Reverse rotation direction")
        self.chk_reverse.setChecked(False)
        self.chk_reverse.setToolTip(
            "If the stage turns the other way than assumed, the volume comes "
            "out mirrored. Check once with an asymmetric sample.")
        form_geom.addRow(self.chk_reverse)

        self._gpu_only = [self.spin_det_blur, self.spin_det_na, self.spin_atten,
                          self.chk_sheet_high, self.chk_cam_flip, self.chk_atten_auto,
                          self.chk_register, self.spin_rayleigh, self.spin_waist,
                          self.combo_reg]
        self.combo_device.currentIndexChanged.connect(self._update_device_controls)
        self._update_device_controls()

        layout.addWidget(grp_geom)

        # ---- Reconstruction ----
        grp_recon = QGroupBox("Reconstruction")
        form_recon = QFormLayout()
        grp_recon.setLayout(form_recon)

        self.spin_output_size = QSpinBox()
        # 0 = auto (the detector width). The range used to start at 32, so
        # "auto" could never be chosen and every slice came out 32 x 32.
        self.spin_output_size.setRange(0, 4096)
        self.spin_output_size.setSpecialValueText("auto")
        self.spin_output_size.setValue(0)
        self.spin_output_size.setSpecialValueText("auto")
        form_recon.addRow("Output size:", self.spin_output_size)

        self.spin_downsample = QDoubleSpinBox()
        self.spin_downsample.setRange(0.05, 1.0)
        self.spin_downsample.setValue(1.0)
        self.spin_downsample.setSingleStep(0.1)
        form_recon.addRow("Downsample:", self.spin_downsample)

        self.combo_interp = QComboBox()
        self.combo_interp.addItems(["Linear (1)", "Cubic (3)"])
        self.combo_interp.setCurrentIndex(1)
        form_recon.addRow("Interpolation:", self.combo_interp)

        self.spin_workers = QSpinBox()
        self.spin_workers.setRange(1, 32)
        self.spin_workers.setValue(4)
        form_recon.addRow("Threads:", self.spin_workers)

        layout.addWidget(grp_recon)

        # ---- Filtering ----
        grp_filter = QGroupBox("Filtering")
        form_filter = QFormLayout()
        grp_filter.setLayout(form_filter)

        self.spin_pre_sigma = QDoubleSpinBox()
        self.spin_pre_sigma.setRange(0, 10)
        self.spin_pre_sigma.setValue(0.0)
        self.spin_pre_sigma.setSingleStep(0.5)
        form_filter.addRow("Pre-filter σ:", self.spin_pre_sigma)

        self.spin_post_sigma = QDoubleSpinBox()
        self.spin_post_sigma.setRange(0, 10)
        self.spin_post_sigma.setValue(0.0)
        self.spin_post_sigma.setSingleStep(0.5)
        form_filter.addRow("Post-filter σ:", self.spin_post_sigma)

        layout.addWidget(grp_filter)

        # ---- Actions ----
        grp_actions = QGroupBox("Actions")
        vbox_actions = QVBoxLayout()
        grp_actions.setLayout(vbox_actions)

        self.btn_estimate_cor = QPushButton("Estimate Center of Rotation")
        self.btn_estimate_cor.clicked.connect(self._estimate_cor)
        vbox_actions.addWidget(self.btn_estimate_cor)

        self.btn_reconstruct = QPushButton("▶  Reconstruct")
        self.btn_reconstruct.setStyleSheet(
            "QPushButton { font-weight: bold; padding: 8px; }"
        )
        self.btn_reconstruct.clicked.connect(self._start_reconstruction)
        vbox_actions.addWidget(self.btn_reconstruct)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setFormat("%p %")
        vbox_actions.addWidget(self.progress_bar)
        self.progress_label = QLabel("")
        self.progress_label.setWordWrap(True)
        self.progress_label.setVisible(False)
        vbox_actions.addWidget(self.progress_label)
        # Ticks once a second so the elapsed time moves even during a long
        # pass that reports nothing.
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(1000)
        self._progress_timer.timeout.connect(self._update_progress_label)

        layout.addWidget(grp_actions)

        # ---- Export ----
        grp_export = QGroupBox("Export")
        hbox_export = QHBoxLayout()
        grp_export.setLayout(hbox_export)

        btn_tiff = QPushButton("Save TIFF")
        btn_tiff.clicked.connect(lambda: self._save_volume("tiff"))
        hbox_export.addWidget(btn_tiff)

        btn_hdf5 = QPushButton("Save HDF5")
        btn_hdf5.clicked.connect(lambda: self._save_volume("hdf5"))
        hbox_export.addWidget(btn_hdf5)

        btn_zarr = QPushButton("Save Zarr")
        btn_zarr.clicked.connect(lambda: self._save_volume("zarr"))
        hbox_export.addWidget(btn_zarr)

        layout.addWidget(grp_export)

        layout.addStretch()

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
                  f"{ax['tilt']:+.4f} px/row ({ax['method']})")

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
            method=self.combo_method.currentData(),
            sheet_fwhm_px=self.spin_sheet_fwhm.value(),
            fusion_iterations=self.spin_fusion_iter.value(),
            fusion_subsets=8,
            fusion_tv=self.spin_fusion_tv.value(),
            fusion_accelerate=self.chk_fusion_accel.isChecked(),
            use_gpu=self.combo_device.currentData(),
            det_blur_px=self.spin_det_blur.value(),
            det_na=self.spin_det_na.value(),
            attenuation=("auto" if self.chk_atten_auto.isChecked()
                         else self.spin_atten.value() / 100.0),
            background=self.chk_background.isChecked(),
            register_views=self.chk_register.isChecked(),
            sheet_rayleigh=self.spin_rayleigh.value(),
            sheet_waist=self.spin_waist.value(),
            regularizer=self.combo_reg.currentText(),
            sheet_from_high=self.chk_sheet_high.isChecked(),
            camera_flip=self.chk_cam_flip.isChecked(),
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

    def _update_device_controls(self, *_):
        """Grey out the parts of the fusion model only the GPU path has."""
        on_gpu = self.combo_device.currentData() == "gpu"
        for w in self._gpu_only:
            w.setEnabled(on_gpu)
        if not on_gpu:
            self.combo_reg.setCurrentText("tv")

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
        )

        # Switch to 3D view
        if self.viewer.dims.ndisplay != 3:
            self.viewer.dims.ndisplay = 3

        info = getattr(self, "_recon_info", {}) or {}
        extra = ""
        if "axis_offset_px" in info:
            extra = (f"; axis {info['axis_offset_px']:+.2f} px, tilt "
                     f"{info['axis_tilt_px_per_row']:+.4f} px/row")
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
