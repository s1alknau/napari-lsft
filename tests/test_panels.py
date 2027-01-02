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


def test_the_light_sheet_runs_during_a_scan(control, messages, until):
    pick(control.camera.combo_source, "simulated")
    pick(control.camera.combo_scene, False)
    control.camera.connect_camera()
    control.lasers.rows[1][2].setChecked(True)
    control.scan.spin_nangles.setValue(3)
    control.scan.spin_settle.setValue(0)
    control.scan.chk_reconstruct.setChecked(False)
    # A real camera without the galvo board: no light sheet, no scan.
    control.camera.combo_source.blockSignals(True)
    pick(control.camera.combo_source, "imswitch-http")
    control.scan.start()
    assert "no light sheet" in messages[-1] and not control.scan.busy
    pick(control.camera.combo_source, "simulated")

    control.galvo = galvo = FakeGalvo()
    control.scan.start()
    until(lambda: control.scan.btn_acquire.isEnabled())
    assert [c[0] for c in galvo.calls] == ["set_sheet", "light_sheet_on", "light_sheet_off"]
    assert "at rest" in control.sheet.lbl_state.text()


@pytest.mark.parametrize("trigger", ["software", "galvo"])
def test_the_exposure_covers_whole_sweeps(control, messages, until, trigger):
    pick(control.camera.combo_source, "simulated")
    pick(control.camera.combo_scene, False)
    control.camera.connect_camera()
    for channel in (1, 2):
        control.lasers.rows[channel][2].setChecked(True)
    control.scan.spin_nangles.setValue(2)
    control.scan.spin_settle.setValue(0)
    control.scan.chk_reconstruct.setChecked(False)
    control.galvo = FakeGalvo()

    # The simulated camera, with the settings a Daheng has.
    used, triggers = [], []
    control.source.set_exposure = lambda us: used.append(us) or us
    control.source.set_gain = lambda db: db
    control.source.use_trigger = triggers.append
    control.camera.combo_source.blockSignals(True)
    control.camera.combo_source.setCurrentIndex(control.camera.combo_source.findData("gxipy"))
    pick(control.camera.combo_trigger, trigger)

    control.sheet.spin_length.setValue(5)  # too long for the 200 Hz asked for
    hz = control.scan._sheet_hz()
    assert 100 < hz < 200
    control.camera.spin_exposure.setValue(50)
    control.lasers._exposure[2].setValue(20)
    used.clear()
    control.scan.start()
    until(lambda: control.scan.btn_acquire.isEnabled())
    sweeps = [us * 1e-6 * hz for us in used[:-1]]  # the last one restores the field
    assert len(sweeps) == 5 and np.allclose(sweeps, np.round(sweeps), atol=1e-6)
    assert {round(n) for n in sweeps} == {round(0.05 * hz), round(0.02 * hz)}
    assert control.camera.spin_exposure.value() == round(1000 * round(0.05 * hz) / hz, 2)
    assert control.lasers._exposure[2].value() == round(1000 * round(0.02 * hz) / hz, 1)
    assert len(triggers) == (2 if trigger == "galvo" else 0)
    said = [m for m in messages if "whole sweeps" in m]
    assert len(said) == 1 and "532 nm 20 to" in said[0]

    # Once it fits, nothing changes any more.
    control.scan.start()
    until(lambda: control.scan.btn_acquire.isEnabled())
    assert len([m for m in messages if "whole sweeps" in m]) == 1

    # A beam that stands still has no sweeps.
    control.sheet.spin_length.setValue(0)
    pick(control.camera.combo_trigger, "software")
    control.camera.spin_exposure.setValue(51)
    control.scan.start()
    until(lambda: control.scan.btn_acquire.isEnabled())
    assert control.camera.spin_exposure.value() == 51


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
    assert viewer.layers["LSFT Reconstruction"].data.shape == (16, 48, 48)
    vol = viewer.layers["LSFT Reconstruction without capillary"].data  # what is seen is saved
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


def test_only_the_chosen_angles_are_used(recon, viewer, messages, until):
    from test_reconstruction import match, scan
    data, seen = recon.data, recon.data.lbl_angles
    stack = scan(120, 720)
    viewer.add_image(stack, name="old file")
    assert data.angles() == (0, 360) and "does not say" in seen.text()
    data.spin_angle_stop.setValue(720)
    assert data.angles() == (0, 720) and "2 turns" in seen.text()

    # A scan of this plugin says it itself.
    about = {"angle_start": 0.0, "angle_step": 6.0}
    viewer.add_image(stack, name="LSFT raw stack", metadata=about)
    assert data.angles() == (0, 720) and "does not say" not in seen.text()
    data.spin_use_stop.setValue(180)
    assert data.angles() == (0, 180) and data.frames == slice(0, 30)
    assert "Uses 30 of 120 frames" in seen.text()
    assert np.array_equal(data.stack(), stack[:30])
    recon.start()
    until(lambda: recon.btn_reconstruct.isEnabled())
    assert match(viewer.layers["LSFT Reconstruction"].data) > 0.99
    data.spin_use_stop.setValue(90)
    assert "Less than half a turn" in seen.text()
    data.spin_use_start.setValue(800)
    data.spin_use_stop.setValue(900)
    assert "No frames" in seen.text()
    recon.start()
    assert "0 to 720" in messages[-1] and not recon._worker.isRunning()

    # Another colour of a scan keeps the choice, another scan does not.
    for name, when in (("a", "today"), ("b", "today"), ("c", "tomorrow")):
        viewer.add_image(stack, name=name, metadata={**about, "scan": when, "laser": name})
    data.combo_layer.setCurrentText("a")
    data.spin_use_stop.setValue(360)
    data.combo_layer.setCurrentText("b")
    assert data.angles() == (0, 360)
    data.combo_layer.setCurrentText("c")
    assert data.angles() == (0, 720)
    data.combo_layer.setCurrentText("old file")  # as typed for it
    assert data.angles() == (0, 720) and "does not say" in seen.text()


def test_a_scan_stores_its_angles(control, viewer, messages, until, tmp_path):
    from napari_lsft._reader import read_hdf5, read_zarr
    pick(control.camera.combo_source, "simulated")
    pick(control.camera.combo_scene, False)
    control.camera.connect_camera()
    control.lasers.rows[1][2].setChecked(True)
    scan = control.scan
    scan.spin_nangles.setValue(12)
    scan.spin_astart.setValue(-90)
    scan.spin_astop.setValue(630)
    scan.spin_settle.setValue(0)
    scan.chk_reconstruct.setChecked(False)
    for name, read in ((None, None), ("s.h5", read_hdf5), ("s.zarr", read_zarr)):
        scan.edit_out.setText(str(tmp_path / name) if name else "")
        scan.start()
        until(lambda: scan.btn_acquire.isEnabled())
        about = (read(str(tmp_path / name))[0][1]["metadata"] if name else
                 viewer.layers["LSFT raw stack"].metadata)
        assert (about["angle_start"], about["angle_step"]) == (-90, 60)


def test_calculation_and_export_are_apart(recon, viewer, messages, until):
    from test_reconstruction import scan
    calculate, export = (recon.tabs.widget(i) for i in (0, 1))
    for card in (recon.data, recon.method, recon.colours, recon.axis, recon.output):
        assert calculate.isAncestorOf(card)
    for card in (recon.contrast, recon.capillary, recon.save, recon.show_card, recon.model):
        assert export.isAncestorOf(card)

    def footer():  # what is seen of the button, the progress and the whole footer
        return [not w.isHidden() for w in (recon._start, recon.progress.bar, recon._footer)]
    viewer.add_image(scan(), name="raw")
    assert footer() == [True, False, True] and "No volume" in recon.lbl_volume.text()
    recon.start()
    recon.tabs.setCurrentIndex(1)
    assert footer() == [False, True, True]  # it goes on, and one sees it
    until(lambda: recon.btn_reconstruct.isEnabled())
    assert footer() == [False, False, False] and recon.tabs.currentIndex() == 1
    until(lambda: "LSFT Reconstruction" in recon.lbl_volume.text())
    first = viewer.layers["LSFT Reconstruction"]
    viewer.add_image(first.data, name="LSFT Reconstruction 532 nm")
    assert "532 nm" in recon.lbl_volume.text()
    viewer.layers.selection.active = first
    assert "532 nm" not in recon.lbl_volume.text()
    recon.tabs.setCurrentIndex(0)
    assert footer() == [True, False, True]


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


def test_new_volumes_come_without_the_capillary(recon, viewer, messages, until):
    from test_capillary import RADIUS, tube
    recon._lasers, recon._infos = ["488 nm", "532 nm"], [{}, {}]
    recon._voxel_um = recon._pixel_um = 1.0
    r = np.hypot(*(np.mgrid[:160, :160] - np.array([82, 75])[:, None, None]))
    outside = r > RADIUS + 3

    def finish(*volumes):
        viewer.layers.clear()
        recon.progress.start()
        recon._on_finished(list(volumes))
        return [la for la in viewer.layers if la.visible]
    # The second colour does not show the wall: the first one tells where it is.
    bright, dark = tube(), tube(wall=0, filling=0)
    shown = finish(bright, dark)
    assert [la.name for la in shown] == ["LSFT Reconstruction 488 nm without capillary",
                                         "LSFT Reconstruction 532 nm without capillary"]
    assert "capillary removed" in messages[-1] and len(viewer.layers) == 4
    for layer, volume in zip(shown, (bright, dark)):
        assert layer.data[:, outside].max() == 0
        assert np.array_equal(layer.data[:, r < 40], volume[:, r < 40])
        assert str(layer.blending) == "additive" and layer.metadata["voxel_um"] == 1.0
    assert np.array_equal(viewer.layers["LSFT Reconstruction 532 nm"].data, dark)
    # The card knows it, and corrects the same layer.
    viewer.layers.selection.active = shown[1]
    until(lambda: "532 nm" in recon.capillary.lbl_found.text())
    assert RADIUS - 5 < recon.capillary.spin_radius.value() < RADIUS + 1
    recon.capillary.spin_radius.setValue(30)
    recon.capillary.btn_remove.click()
    assert len(viewer.layers) == 4 and shown[1].data[:, r > 33].max() == 0
    # Bright parts outside the wall in one colour, or no wall at all: hands off.
    spill = dark.copy()
    spill[:, (r > 60) & (r < 70)] = 0.9
    recon._lasers = ["488 nm", "532 nm"]
    assert len(finish(bright, spill)) == 2 == len(viewer.layers)
    assert "not removed" in messages[-1]
    assert len(finish(dark, dark)) == 2 == len(viewer.layers) and "not removed" in messages[-1]


def test_the_radius_is_filled_in(recon, viewer, messages, until):
    from test_capillary import RADIUS, tube
    card, spin = recon.capillary, recon.capillary.spin_radius
    first = viewer.add_image(tube(), name="LSFT Reconstruction")
    until(lambda: spin.value() > 0)
    found = spin.value()
    assert RADIUS - 5 < found < RADIUS + 1 and "found" in card.lbl_found.text()
    spin.setValue(40)
    assert "by hand" in card.lbl_found.text()
    # Another volume gets its own, the typed one stays with the first.
    second = viewer.add_image(tube(sample_at=30.0), name="LSFT Reconstruction")
    until(lambda: spin.value() != 40)
    assert RADIUS - 5 < spin.value() < RADIUS + 1
    viewer.layers.selection.active = first
    until(lambda: spin.value() == 40)
    card.btn_remove.click()
    result = viewer.layers["LSFT Reconstruction without capillary"]
    r = np.hypot(*(np.mgrid[:160, :160] - np.array([82, 75])[:, None, None]))
    assert result.data[:, r > 42].max() == 0 and result.data[:, r < 38].max() > 0
    viewer.layers.selection.active = result  # the field stays with its original
    until(lambda: not card._later.isActive())
    assert spin.value() == 40
    card.btn_find.click()
    assert spin.value() == found and second.visible
    viewer.layers.clear()
    until(lambda: spin.value() == 0)


def test_contrast(recon, viewer, messages, until):
    from test_capillary import tube
    from napari_lsft._reconstruction import display_limits
    card = recon.contrast
    card.btn_auto.click()
    assert "No reconstruction" in messages[-1]
    volume = tube()
    layer = viewer.add_image(volume, name="LSFT Reconstruction", contrast_limits=(0.0, 0.5))
    until(lambda: card.spin_white.value() == 0.5)
    card.btn_auto.click()
    np.testing.assert_allclose(layer.contrast_limits, display_limits(volume))
    assert abs(card.spin_white.value() - layer.contrast_limits[1]) < 0.001
    card.spin_white.setValue(0.3)
    assert layer.contrast_limits[1] == 0.3
    card.spin_black.setValue(0.4)  # above white: white makes room
    assert layer.contrast_limits[0] == 0.4 < layer.contrast_limits[1]
    card.spin_white.setValue(0.0)
    assert layer.contrast_limits[0] == 0 < layer.contrast_limits[1]
    layer.contrast_limits = (0.1, 0.9)  # napari's own slider
    assert (card.spin_black.value(), card.spin_white.value()) == (0.1, 0.9)
    viewer.layers.clear()
    until(lambda: "as soon as" in card.lbl_layer.text())


def test_a_doubtful_radius_warns(recon, viewer, messages, until):
    """No capillary to see: the edge found belongs to the sample."""
    from test_capillary import tube
    source = viewer.add_image(tube(wall=0, filling=0), name="LSFT Reconstruction")
    until(lambda: "volume" not in recon.capillary.lbl_found.text())
    assert "bright parts" in recon.capillary.lbl_found.text()
    recon.capillary.btn_remove.click()
    assert "original volume is kept" in messages[-1] and source.data.max() > 0.5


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


class ReferenceCamera:
    """Looks at the 100 um grid of the test scene (4 um per pixel)."""
    camera_id, binning = "Test camera", None

    def __init__(self):
        from napari_lsft._devices.scene import SceneRig
        self.scene = SceneRig()
        self.at = (-1400, 1400, 10)

    def get_frame(self):
        noise = np.random.default_rng(0).normal(0, 0.01, (240, 240))
        return self.scene.render(*self.at) + noise


def test_measure_the_pixel_size(control, viewer, messages):
    card = control.objective
    assert not card.btn_measure.isEnabled()  # no camera yet
    control.source = camera = ReferenceCamera()
    card.refresh()
    card.combo.setCurrentText("10x")
    assert "Not measured" in card.lbl_pixel.text() and card.for_scan()((240, 240)) == {}
    other = viewer.add_image(np.zeros((5, 5)), name="something")
    card.spin_um.setValue(100)
    card.measure()
    assert "Check: a blue line" in card.lbl_result.text() and not other.visible
    assert len(viewer.layers["LSFT reference lines"].data) in (9, 10)
    card.save()
    assert len(viewer.layers) == 1 and other.visible
    about = card.for_scan()((240, 240))
    assert about["pixel_um"] == pytest.approx(4, rel=5e-3) and about["objective"] == "10x"
    assert card.for_scan()((120, 120)) == {}  # binned, but the camera cannot say so
    # Another objective has its own; the first one is not forgotten.
    card.combo.setCurrentText("20x")
    assert card.for_scan()((240, 240)) == {}
    card.measure()
    assert "about 2 µm is expected" in card.lbl_result.text()  # it is still the 10x
    card.spin_um.setValue(50)
    assert "expected" not in card.lbl_result.text()
    card.combo.setCurrentText("10x")
    assert not card.btn_save.isEnabled()
    from napari_lsft._panels.objective import ObjectiveCard
    again = ObjectiveCard(control)  # after a restart
    assert again.name == "10x" and again.for_scan()((240, 240)) == about
    # A camera that knows its binning: any may be used later.
    camera.binning, camera.camera_id = 2, "Daheng 1"
    card.refresh()
    card.spin_um.setValue(100)
    card.measure()
    card.save()
    camera.binning = 4
    assert card.for_scan()((1, 1))["pixel_um"] == pytest.approx(8, rel=5e-3)


def test_measure_a_known_length(control, viewer, messages):
    card = control.objective
    control.source = camera = ReferenceCamera()
    card.refresh()
    camera.at = (0, 0, 30)  # the polyp: no lines to be found
    card.measure()
    assert "No evenly spaced lines" in card.lbl_result.text() and not card.btn_save.isEnabled()
    pick(card.combo_reference, "length")
    card.spin_um.setValue(600)
    card.measure()
    line = viewer.layers["LSFT reference lines"]
    line.data = [np.array([[20.0, 30.0], [140.0, 120.0]])]
    assert "4 µm per pixel (150.0 px long)" in card.lbl_result.text()
    card.save()
    assert card.for_scan()((240, 240))["pixel_um"] == 4


def test_the_scan_takes_its_pixel_size_along(control, recon, viewer, messages, until, tmp_path):
    pick(control.camera.combo_source, "simulated")
    pick(control.camera.combo_scene, False)
    control.camera.connect_camera()
    card = control.objective
    card._known[card.name]["SimulatedRig"] = {"um": 1.5, "shape": [48, 96], "date": "x"}
    control.lasers.rows[1][2].setChecked(True)
    control.scan.chk_reconstruct.setChecked(False)
    control.scan.spin_nangles.setValue(4)
    control.scan.spin_settle.setValue(0)
    for name in ("raw.h5", "raw.zarr"):
        control.scan.edit_out.setText(str(tmp_path / name))
        control.scan.start()
        until(lambda: control.scan.btn_acquire.isEnabled())
        from napari_lsft._reader import napari_get_reader
        path = str(tmp_path / name)
        meta = napari_get_reader(path)(path)[0][1]["metadata"]
        assert meta["pixel_um"] == 1.5 and meta["objective"] == card.name
        assert meta["light_sheet"] == "Simulation: small phantom"
    assert viewer.layers["LSFT raw stack"].metadata["pixel_um"] == 1.5
    control.lasers.btn_all_off.click()
    control.camera.disconnect_camera()


def test_only_raw_stacks_are_offered(recon, viewer):
    combo, stack = recon.data.combo_layer, np.zeros((4, 8, 8))

    def offered():
        return [combo.itemText(i) for i in range(combo.count())]
    result = viewer.add_image(stack, name="LSFT Reconstruction")
    viewer.add_image(stack, name="LSFT Reconstruction without capillary")
    assert offered() == [] and recon.data.layer is None
    viewer.add_image(stack, name="my file")
    viewer.add_image(stack, name="another file")
    assert combo.currentText() == "my file"  # a file does not change the choice
    for name in ("LSFT raw stack", "LSFT raw stack [1]"):  # a new scan does
        viewer.add_image(stack, name="LSFT raw stack")
        assert combo.currentText() == name
    viewer.add_image(stack, name="LSFT Reconstruction")
    viewer.layers.remove(result)
    assert combo.currentText() == "LSFT raw stack [1]"
    assert offered() == ["my file", "another file", "LSFT raw stack", "LSFT raw stack [1]"]


def test_pixel_size_follows_the_scan(recon, viewer):
    method, choose = recon.method, recon.data.combo_layer.setCurrentText
    pick(method.combo_method, "fusion")
    method.spin_pixel.setValue(2.5)
    stack = np.zeros((4, 48, 96))
    viewer.add_image(stack, name="a", metadata={"pixel_um": 1.04, "objective": "10x"})
    viewer.add_image(stack, name="b", metadata={"pixel_um": 0.52, "objective": "20x"})
    viewer.add_image(stack, name="old")
    viewer.add_image(stack, name="sim", metadata={
        "light_sheet": "Simulation: test scene", "pixel_um": 3.99, "objective": "10x"})
    for name, um, said in (("a", 1.04, "10x"), ("b", 0.52, "20x"), ("sim", 4.0, ""),
                           ("a", 1.04, "10x"), ("old", 2.5, ""), ("sim", 4.0, ""),
                           ("old", 2.5, ""), ("b", 0.52, "20x")):
        choose(name)
        assert method.pixel_um == um and said in method.lbl_pixel_from.text()
        assert method.lbl_pixel_from.isHidden() == (not said)
    method.spin_pixel.setValue(0.6)  # typed: counts for this scan ...
    assert method.pixel_um == 0.6 and method.lbl_pixel_from.isHidden()
    choose("a")  # ... but not for the next one
    assert method.pixel_um == 1.04
