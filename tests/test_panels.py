"""The two napari panels, driven like a user would, without any hardware."""

import numpy as np
import pytest


def pick(combo, data):
    index = combo.findData(data)
    assert index >= 0
    combo.setCurrentIndex(index)


@pytest.fixture
def control(viewer, messages):
    from napari_lsft._control_widget import LSFTControlWidget
    widget = LSFTControlWidget(viewer)
    yield widget
    widget.stage_panel.shutdown()
    widget._close_camera()


@pytest.fixture
def recon(viewer, messages):
    from napari_lsft._widget import LSFTReconstructionWidget
    return LSFTReconstructionWidget(viewer)


def test_nothing_works_unconnected(control, messages):
    control._start_acquire()
    assert "Connect both" in messages[-1]
    channel = 1
    control._laser_rows[channel][2].setChecked(True)
    assert not control._laser_rows[channel][2].isChecked()  # rolled back
    control._galvo_on()
    assert "galvo board" in messages[-1]


def test_simulated_scan(control, viewer, messages, until):
    pick(control.combo_source, "simulated")
    pick(control.combo_scene, False)
    control._connect_camera()
    control.chk_auto_galvo.setChecked(False)
    control._start_acquire()
    assert "No laser line" in messages[-1]
    control._laser_rows[1][2].setChecked(True)
    assert control.controller._laser > 0
    control.btn_live.setChecked(True)
    until(lambda: "LSFT live" in viewer.layers)
    control.spin_nangles.setValue(40)
    control.spin_settle.setValue(0)
    control._start_acquire()
    assert not control.btn_live.isChecked()  # the scan has the camera
    until(lambda: control.btn_acquire.isEnabled())
    assert viewer.layers["LSFT raw stack"].data.shape == (40, 48, 96)
    assert viewer.layers["LSFT Reconstruction"].data.shape == (48, 96, 96)
    control.btn_all_off.click()
    assert control._laser_lines_on() == {} and control.source._laser == 0
    control._disconnect_camera()
    assert control.source is None and control.controller is None


def test_stage_in_the_test_scene(control, viewer, messages, until):
    stage = control.stage_panel
    pick(control.combo_source, "simulated")
    pick(control.combo_scene, True)
    control._connect_camera()
    pick(stage.combo_drive, "sim")
    stage._connect()
    stage.stage.speed_um_s = 20000
    control._laser_rows[1][2].setChecked(True)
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
    control.spin_nangles.setValue(6)
    control.chk_reconstruct.setChecked(False)
    control.chk_auto_galvo.setChecked(False)
    control._start_acquire()
    stage._jog("X", 1)
    assert not stage.busy
    until(lambda: control.btn_acquire.isEnabled())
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
    control.grp_sheet.setEnabled(True)
    control.spin_sheet_len.setValue(1.7)
    control._galvo_on()
    name, sheet = galvo.calls[0]
    assert name == "set_sheet" and sheet["axis"] == "X" and sheet["width"] > 0
    assert "running" in control.lbl_sheet_state.text()
    assert "150 Hz" in control.lbl_sheet_state.text()
    control.spin_sheet_hz.setValue(5000)
    assert "capped" in control.lbl_sheet_geom.text()
    assert control.btn_sheet_on.text() == "Apply changes"
    control.spin_aim_x.setValue(0.5)
    control._galvo_aim()
    assert "held" in control.lbl_sheet_state.text()
    control._galvo_rest()
    assert "at rest" in control.lbl_sheet_state.text()
    control._disconnect_galvo()  # parks the mirrors before it lets go
    assert [c[0] for c in galvo.calls[-2:]] == ["light_sheet_off", "close"]
    assert control.galvo is None and not control.grp_sheet.isEnabled()


def test_lasers_go_out_before_the_board_is_released(control):
    calls = []

    class Board:
        def __getattr__(self, name):
            return lambda *a, **k: calls.append((name, a))
    control.controller = Board()
    control._laser_rows[4][1].setValue(99)
    control._laser_rows[4][2].setChecked(True)
    assert calls == [("laser_on", (99, 4))]
    control._laser_rows[4][1].setValue(120)  # a running line follows
    assert calls[-1] == ("laser_on", (120, 4))
    control._disconnect_esp32()
    names = [c[0] for c in calls[2:]]
    assert names == ["laser_off"] * 4 + ["close"] and control.controller is None


def test_reconstruction_panel(recon, viewer, messages, until, tmp_path, monkeypatch):
    from qtpy.QtWidgets import QFileDialog
    from test_reconstruction import scan
    recon._start_reconstruction()
    assert "No input layer" in messages[-1]
    viewer.add_image(scan(), name="raw")
    assert "90 frames" in recon.lbl_data.text()
    recon._estimate_cor()
    assert "Axis offset" in messages[-1]
    recon._start_reconstruction()
    until(lambda: recon.btn_reconstruct.isEnabled())
    assert "Reconstruction complete" in messages[-1]
    vol = viewer.layers["LSFT Reconstruction"].data
    assert vol.shape == (16, 48, 48)
    import h5py
    import tifffile
    for fmt, name in (("tiff", "v.tif"), ("hdf5", "v.h5"), ("zarr", "v.zarr")):
        path = tmp_path / name
        monkeypatch.setattr(QFileDialog, "getSaveFileName",
                            lambda *a, p=path, **k: (str(p), ""))
        recon._save_volume(fmt)
        assert path.exists() and "Saved" in messages[-1]
    assert np.allclose(tifffile.imread(tmp_path / "v.tif"), vol)
    with h5py.File(tmp_path / "v.h5") as f:
        assert np.allclose(f["reconstruction"], vol)


def test_fusion_settings_show_when_chosen(recon):
    assert recon.card_fusion.isHidden()
    pick(recon.combo_method, "fusion")
    assert not recon.card_fusion.isHidden()
    pick(recon.combo_device, "cpu")
    assert not recon.combo_reg.isEnabled()
    recon.chk_auto_center.setChecked(False)
    assert recon.spin_axis_tilt.isEnabled()


def test_fusion_from_the_panel(recon, viewer, messages, until):
    from test_reconstruction import scan
    viewer.add_image(scan(40, sheet_sigma=3.0)[:, :6], name="raw")
    pick(recon.combo_method, "fusion")
    pick(recon.combo_device, "cpu")
    recon.spin_fusion_iter.setValue(1)
    recon.spin_sheet_fwhm.setValue(7)
    recon._start_reconstruction()
    until(lambda: recon.btn_reconstruct.isEnabled(), 60)
    assert "fusion, sheet FWHM 7.0 px, 1 passes" in messages[-1]
    assert "on CPU" in messages[-1]
