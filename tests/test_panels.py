"""The two napari panels, driven like a user would, without any hardware."""

import numpy as np
import pytest


def pick(combo, data):
    index = combo.findData(data)
    assert index >= 0
    combo.setCurrentIndex(index)


def press(card, text):
    from qtpy.QtWidgets import QPushButton
    next(b for b in card.findChildren(QPushButton) if b.text() == text).click()


@pytest.fixture
def control(viewer, messages):
    from napari_lsft._control_widget import LSFTControlWidget
    widget = LSFTControlWidget(viewer)
    yield widget
    widget.stage.shutdown()
    widget.camera.release()


@pytest.fixture
def recon(viewer, messages):
    from napari_lsft._widget import LSFTReconstructionWidget
    return LSFTReconstructionWidget(viewer)


def test_nothing_works_unconnected(control, messages):
    control.scan.start()
    assert "Connect both" in messages[-1]
    channel = 1
    control.lasers.rows[channel][2].setChecked(True)
    assert not control.lasers.rows[channel][2].isChecked()  # rolled back
    control.sheet.switch_on()
    assert "galvo board" in messages[-1]


def test_simulated_scan(control, viewer, messages, until):
    pick(control.camera.combo_source, "simulated")
    pick(control.camera.combo_scene, False)
    control.camera.connect_camera()
    control.scan.chk_auto_galvo.setChecked(False)
    control.scan.start()
    assert "No laser line" in messages[-1]
    control.lasers.rows[1][2].setChecked(True)
    assert control.controller._laser > 0
    control.camera.btn_live.setChecked(True)
    until(lambda: "LSFT live" in viewer.layers)
    control.scan.spin_nangles.setValue(40)
    control.scan.spin_settle.setValue(0)
    control.scan.start()
    assert not control.camera.btn_live.isChecked()  # the scan has the camera
    until(lambda: control.scan.btn_acquire.isEnabled())
    raw = viewer.layers["LSFT raw stack"]
    assert raw.data.shape == (40, 48, 96)
    assert raw.metadata["light_sheet"] == "Simulation: small phantom"
    assert viewer.layers["LSFT Reconstruction"].data.shape == (48, 96, 96)
    control.lasers.btn_all_off.click()
    assert control.lasers.lines_on() == {} and control.source._laser == 0
    control.camera.disconnect_camera()
    assert control.source is None and control.controller is None


def test_stage_in_the_test_scene(control, viewer, messages, until):
    stage = control.stage
    pick(control.camera.combo_source, "simulated")
    pick(control.camera.combo_scene, True)
    control.camera.connect_camera()
    pick(stage.combo_drive, "sim")
    stage._connect()
    stage.stage.speed_um_s = 20000
    control.lasers.rows[1][2].setChecked(True)
    assert stage.combo_saved.count() == 7

    def idle():
        return not stage.busy
    stage.combo_saved.setCurrentText("Star target")
    stage._go_saved()
    until(idle)
    assert abs(stage.stage.position()["X"] - 1400) < 0.1
    stage._autofocus()
    until(idle)
    assert "Focus found at Z = 40" in messages[-1]
    stage.spin_jog_z.setValue(400)
    stage._jog("Z", 1)
    until(idle)
    assert "outside" in messages[-1]
    # Locked while a scan runs.
    control.scan.spin_nangles.setValue(6)
    control.scan.chk_reconstruct.setChecked(False)
    control.scan.chk_auto_galvo.setChecked(False)
    control.scan.start()
    stage._jog("X", 1)
    assert not stage.busy
    until(lambda: control.scan.btn_acquire.isEnabled())
    stage.disconnect_stage()
    assert control.source.stage is None and stage.combo_saved.count() == 0


class FakeGalvo:
    sheet_hz = 150.0
    can_trigger = True

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, kwargs))
            return True
        return call


def test_sheet(control, messages):
    control.galvo = galvo = FakeGalvo()
    control.sheet.setEnabled(True)
    control.sheet.spin_length.setValue(1.7)
    control.sheet.switch_on()
    name, sheet = galvo.calls[0]
    assert name == "set_sheet" and sheet["axis"] == "X" and sheet["width"] > 0
    assert "running" in control.sheet.lbl_state.text()
    assert "150 Hz" in control.sheet.lbl_state.text()
    control.sheet.spin_hz.setValue(5000)
    assert "capped" in control.sheet.lbl_geometry.text()
    assert control.sheet.btn_on.text() == "Apply changes"
    control.sheet.spin_aim_x.setValue(0.5)
    control.sheet.aim()
    assert "held" in control.sheet.lbl_state.text()
    control.sheet.to_rest()
    assert "at rest" in control.sheet.lbl_state.text()
    control.boards.disconnect_galvo()  # parks the mirrors before it lets go
    assert [c[0] for c in galvo.calls[-2:]] == ["light_sheet_off", "close"]
    assert control.galvo is None and not control.sheet.isEnabled()


def test_lasers_go_out_before_the_board_is_released(control):
    calls = []

    class Board:
        def __getattr__(self, name):
            return lambda *a, **k: calls.append((name, a))
    control.controller = Board()
    control.lasers.rows[4][1].setValue(99)
    control.lasers.rows[4][2].setChecked(True)
    assert calls == [("laser_on", (99, 4))]
    control.lasers.rows[4][1].setValue(120)  # a running line follows
    assert calls[-1] == ("laser_on", (120, 4))
    control.boards.disconnect_lsft()
    names = [c[0] for c in calls[2:]]
    assert names == ["laser_off"] * 4 + ["close"] and control.controller is None


def test_reconstruction_panel(recon, viewer, messages, until, tmp_path, monkeypatch):
    from qtpy.QtWidgets import QFileDialog
    from test_reconstruction import scan
    recon.start()
    assert "No input layer" in messages[-1]
    viewer.add_image(scan(), name="raw")
    assert "90 frames" in recon.data.lbl_data.text()
    recon.axis.measure()
    assert "Axis offset" in messages[-1]
    recon.start()
    until(lambda: recon.btn_reconstruct.isEnabled())
    assert "Reconstruction complete" in messages[-1]
    vol = viewer.layers["LSFT Reconstruction"].data
    assert vol.shape == (16, 48, 48)
    import h5py
    import tifffile
    for fmt, name in (("TIFF", "v.tif"), ("HDF5", "v.h5"), ("Zarr", "v.zarr")):
        path = tmp_path / name
        monkeypatch.setattr(QFileDialog, "getSaveFileName",
                            lambda *a, p=path, **k: (str(p), ""))
        press(recon.save, fmt)
        assert path.exists() and "Saved" in messages[-1]
    assert np.allclose(tifffile.imread(tmp_path / "v.tif"), vol)
    with h5py.File(tmp_path / "v.h5") as f:
        assert np.allclose(f["reconstruction"], vol)


def test_the_volume_is_saved_not_the_raw_stack(recon, viewer, messages, tmp_path,
                                               monkeypatch):
    import tifffile
    from qtpy.QtWidgets import QFileDialog
    path = tmp_path / "v.tif"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    viewer.add_image(np.zeros((3, 4, 4)), name="LSFT raw stack")
    press(recon.save, "TIFF")
    assert "No reconstruction" in messages[-1] and not path.exists()
    first = viewer.add_image(np.full((3, 4, 4), 1.0), name="LSFT Reconstruction")
    viewer.add_image(np.full((3, 4, 4), 2.0), name="LSFT Reconstruction")
    viewer.layers.selection.clear()
    press(recon.save, "TIFF")
    assert tifffile.imread(path).max() == 2  # the newest
    viewer.layers.selection.active = first
    press(recon.save, "TIFF")
    assert tifffile.imread(path).max() == 1  # the chosen one


def test_remove_the_capillary(recon, viewer, messages):
    from test_capillary import tube
    card = recon.capillary
    card.btn_remove.click()
    assert "No reconstruction" in messages[-1]
    volume = tube()
    source = viewer.add_image(volume.copy(), name="LSFT Reconstruction")
    card.btn_remove.click()
    result = viewer.layers["LSFT Reconstruction without capillary"]
    assert np.array_equal(source.data, volume) and not source.visible
    outside = np.count_nonzero(result.data)
    card.spin_radius.setValue(30)  # again, from the original, into the same layer
    card.btn_remove.click()
    assert len(viewer.layers) == 2 and 0 < np.count_nonzero(result.data) < outside
    # Without a capillary nothing is cut off the sample.
    card.spin_radius.setValue(0)
    viewer.add_image(tube(wall=0, filling=0), name="LSFT Reconstruction")
    card.btn_remove.click()
    assert len(viewer.layers) == 3 and "Nothing was removed" in messages[-1]


def test_fusion_settings_show_when_chosen(recon):
    assert recon.method.details_card.isHidden()
    pick(recon.method.combo_method, "fusion")
    assert not recon.method.details_card.isHidden()
    pick(recon.method.combo_device, "cpu")
    details = recon.method.details
    assert details.combo_reg.isEnabled() and details.spin_det_blur.isEnabled()
    assert details.spin_atten.isEnabled()
    details.chk_atten_auto.setChecked(True)  # replaces the typed value
    assert not details.spin_atten.isEnabled()
    details.chk_atten_auto.setChecked(False)
    recon.axis.chk_auto_center.setChecked(False)
    assert recon.axis.spin_axis_tilt.isEnabled()


def test_optics_in_micrometres(recon):
    method, details = recon.method, recon.method.details
    pick(method.combo_method, "fusion")
    method.spin_pixel.setValue(2)
    details.spin_det_blur.setValue(1)
    details.spin_atten.setValue(0.5)
    fusion = method.fusion()
    assert fusion.sheet_fwhm_px == 65 and fusion.optics.sheet_rayleigh == 700
    assert fusion.optics.det_blur_px == 0.5
    assert abs(fusion.optics.attenuation - 0.01) < 1e-9  # per px: twice that per um
    # A simulation brings its own pixel size and gives the typed one back.
    pick(method.combo_sheet, "Simulation: test scene")
    assert method.fusion().sheet_fwhm_px == 3.5 and not method.spin_pixel.isEnabled()
    pick(method.combo_sheet, "Simulation: small phantom")
    pick(method.combo_sheet, "LSFT adapter (calculated)")
    assert method.pixel_um == 2 and method.spin_pixel.isEnabled()
    details.spin_waist.setValue(50)
    assert method.combo_sheet.currentText() == "Own values"
    assert method.fusion().optics.sheet_waist == 25 and method.spin_sheet_fwhm.value() == 130


def test_simulated_scans_bring_their_light_sheet(recon, viewer):
    method = recon.method
    method.spin_pixel.setValue(3.6)
    for name in ("Simulation: small phantom", "Simulation: test scene"):
        viewer.add_image(np.zeros((4, 48, 96)), name=name, metadata={"light_sheet": name})
        recon.data.combo_layer.setCurrentText(name)
        assert method.combo_sheet.currentData() == name
        assert "simulated" in recon.data.lbl_data.text()
    # Another choice stays while the same stack is used ...
    pick(method.combo_sheet, "LSFT adapter (calculated)")
    viewer.add_image(np.zeros((4, 48, 96)), name="real")
    assert method.combo_sheet.currentData() == "LSFT adapter (calculated)"
    # ... and a real scan gets back what was set before the simulated one.
    recon.data.combo_layer.setCurrentText("Simulation: small phantom")
    recon.data.combo_layer.setCurrentText("real")
    assert method.combo_sheet.currentData() == "LSFT adapter (calculated)"
    assert method.pixel_um == 3.6 and "simulated" not in recon.data.lbl_data.text()
    # Not recognised as simulated: the sheet is far too thick for the images.
    pick(method.combo_method, "fusion")
    assert "36 px thick in images 96 px wide" in method.problem(96)


def test_size_of_the_result(recon, viewer, messages):
    from napari_lsft._reconstruction import reconstruct_volume
    assert recon.lbl_result.isHidden()
    raw = np.random.default_rng(0).random((8, 48, 96), dtype=np.float32)
    viewer.add_image(raw, name="raw")
    assert recon.lbl_result.text() == "Result: 48 x 96 x 96 voxels"
    for factor in (0.35, 0.53, 0.05):
        recon.output.spin_downsample.setValue(factor)
        shape = reconstruct_volume(raw, 0, 360, auto_center=False, downsample=factor).shape
        assert recon.output.volume_shape(raw.shape[1:]) == shape
    assert "Too small" in recon.lbl_result.text() and "2 x 5 x 5" in recon.lbl_result.text()
    recon.start()
    assert "only 2 x 5 x 5 voxels" in messages[-1] and recon._worker is None
    recon.output.spin_downsample.setValue(0.5)
    assert recon.output.problem((48, 96)) is None and "48 x 48" in recon.lbl_result.text()
    recon.output.spin_output_size.setValue(8)
    assert recon.output.problem((48, 96))
    recon.output.spin_output_size.setValue(0)
    recon.output.spin_downsample.setValue(1)
    assert recon.output.problem((10, 20)) is None  # small from the start


@pytest.mark.parametrize("language", ["de_DE", "en_US"])
def test_a_dot_is_a_decimal_sign(recon, language):
    from qtpy.QtCore import QLocale, Qt
    from qtpy.QtTest import QTest
    for spin, text, value in ((recon.output.spin_downsample, "0.5", 0.5),
                              (recon.method.spin_pixel, "3.6", 3.6)):
        spin.setLocale(QLocale(language))
        spin.selectAll()
        QTest.keyClicks(spin, text)
        QTest.keyClick(spin, Qt.Key_Return)
        assert spin.value() == value


def test_fusion_from_the_panel(recon, viewer, messages, until):
    from test_reconstruction import scan
    viewer.add_image(scan(40, sheet_sigma=3.0)[:, :6], name="raw")
    pick(recon.method.combo_method, "fusion")
    pick(recon.method.combo_device, "cpu")
    recon.method.spin_fusion_iter.setValue(1)
    recon.start()
    assert "Enter the pixel size" in messages[-1]
    recon.method.spin_pixel.setValue(2)
    recon.start()
    assert "65 px thick in images 48 px wide" in messages[-1]
    recon.method.spin_sheet_fwhm.setValue(14)
    recon.start()
    until(lambda: recon.btn_reconstruct.isEnabled(), 60)
    assert "fusion, sheet FWHM 7.0 px, 1 passes" in messages[-1]
    assert "on CPU" in messages[-1]
