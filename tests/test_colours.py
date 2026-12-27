"""A scan with several laser lines: one image per line at every angle, volumes
that fit together."""

import numpy as np
import pytest

from napari_lsft._acquire import acquire_stack
from napari_lsft._devices.scene import ALL, RED, REST, SceneRig
from napari_lsft._devices.simulate import SimulatedRig
from napari_lsft._reconstruction import reconstruct_colours, reconstruct_volume


class Log:
    """Board and camera in one: writes down what happens; a frame shows which
    lines are on."""

    exposes_on_request = True

    def __init__(self, fail_at=None):
        self.calls, self.on, self.fail_at = [], {3: 9}, fail_at  # one left on

    def laser_on(self, value, channel):
        self.on[channel] = value
        self.calls.append(f"on{channel}")

    def laser_off(self, channel):
        self.on.pop(channel, None)
        self.calls.append(f"off{channel}")

    def rotate(self, *_, **__):
        self.calls.append("turn")

    def set_exposure(self, us):
        self.calls.append(f"exp{us}")

    def get_frame(self):
        if self.fail_at is not None and self.calls.count("frame") == self.fail_at:
            raise RuntimeError("camera")
        self.calls.append("frame")
        return np.full((3, 4), sum(c * 1000 + v for c, v in self.on.items()), np.uint16)


def test_one_image_per_line_at_every_angle(tmp_path):
    rig = Log()
    out = acquire_stack(rig, rig, 3, laser_lines={3: 30, 1: 10}, one_by_one=True, settle=0,
                        auto_galvo=False, output=str(tmp_path / "scan.h5"),
                        line_names={1: "488 nm", 3: "632 nm"}, exposures={1: 500},
                        about=lambda shape: {"scan": "today", "laser": "both"})
    assert list(out) == [3, 1] and out[1].shape == (3, 3, 4)
    assert np.all(out[3] == 3030) and np.all(out[1] == 1010)  # never two at once
    angle = ["on3", "frame", "off3", "exp500", "on1", "frame", "off1"]
    assert rig.calls == ["off3", "off1", *angle, "turn", *angle, "turn", *angle, "off3", "off1"]

    from napari_lsft._reader import read_hdf5
    assert sorted(p.name for p in tmp_path.iterdir()) == ["scan_488nm.h5", "scan_632nm.h5"]
    data, about, _ = read_hdf5(str(tmp_path / "scan_488nm.h5"))[0]
    assert np.all(data == 1010)
    assert about["metadata"]["laser"] == "488 nm" and about["metadata"]["scan"] == "today"


def test_all_lasers_go_out_when_the_camera_fails():
    rig = Log(fail_at=3)
    with pytest.raises(RuntimeError, match="camera"):
        acquire_stack(rig, rig, 5, laser_lines={3: 30, 1: 10}, one_by_one=True, settle=0,
                      auto_galvo=False)
    assert rig.on == {}


def test_a_camera_with_older_images_gets_time(monkeypatch):
    from napari_lsft import _acquire
    waits = []
    monkeypatch.setattr(_acquire.time, "sleep", waits.append)
    for on_request in (True, False):
        waits.clear()
        rig = Log()
        rig.exposes_on_request = on_request
        acquire_stack(rig, rig, 2, laser_lines={1: 1, 2: 1}, one_by_one=True, settle=0.2,
                      auto_galvo=False)
        assert waits.count(0.2) == (2 if on_request else 6)


def test_the_lines_show_different_parts_of_the_scene():
    rig = SceneRig(noise=0.0)
    y, x = np.linspace(-400, 400, 90)[:, None], np.linspace(-290, 290, 90)[None, :]
    whole, red, rest = (rig.section(y, x, part=p) for p in (ALL, RED, REST))
    assert np.all(whole >= np.maximum(red, rest) - 1e-9)
    body = np.abs(y[:, 0] + 200) < 30
    assert red[body].max() < 0.4 < rest[body].max()  # the spot is higher up
    assert red[y[:, 0] > 150].max() > 0.5 > rest[y[:, 0] > 150].max()
    rig.laser_on(100, 2)
    red_only = rig.get_frame().astype(float)
    rig.laser_on(100, 4)
    both = rig.get_frame().astype(float)
    rig.laser_off(2)
    assert np.allclose(both, red_only + rig.get_frame(), atol=2)


def test_axis_and_wobble_are_shared():
    """A dim second colour, too noisy to find the axis in, still lands in the
    same place as the bright one."""
    rig = SimulatedRig(n_x=16, size=48, noise=0.005, axis_offset=2.5, wobble=1.0)
    bright = acquire_stack(rig, rig, 60, 0, 360, laser_value=255, settle=0, auto_galvo=False)
    rng = np.random.default_rng(0)
    dim = np.clip(bright / 40.0 + 500 + rng.normal(0, 250, bright.shape), 0, None)
    how = dict(angle_start=0, angle_stop=360, correct_wobble=True)
    alone_info = {}
    alone = reconstruct_volume(bright, info=alone_info, **how)
    steps, infos = [], [{}, {}]
    first, second = reconstruct_colours([bright, dim], infos, lambda *a: steps.append(a), **how)
    assert abs(infos[1]["axis_offset_px"] - alone_info["axis_offset_px"]) < 0.1
    assert infos[0]["axis_offset_px"] == infos[1]["axis_offset_px"]
    assert np.corrcoef(first.ravel(), alone.ravel())[0, 1] > 0.995
    assert np.corrcoef(first.ravel(), second.ravel())[0, 1] > 0.6
    done = [s[0] / s[1] for s in steps]
    assert done == sorted(done) and done[-1] == 1 and "Colour 2 of 2" in steps[-1][2]
    # Smaller frames: axis and shifts are converted, not found anew.
    small = reconstruct_colours([bright, dim], downsample=0.5, **how)[0]
    expected = reconstruct_volume(bright, downsample=0.5, **how)
    assert np.corrcoef(small.ravel(), expected.ravel())[0, 1] > 0.995
    with pytest.raises(ValueError, match="same number"):
        reconstruct_colours([bright, dim[:50]], **how)


def test_scan_and_reconstruct_in_the_panels(viewer, messages, until, tmp_path):
    from napari_lsft._control_widget import LSFTControlWidget
    from napari_lsft._widget import LSFTReconstructionWidget
    from test_panels import pick
    control, recon = LSFTControlWidget(viewer), LSFTReconstructionWidget(viewer)
    try:
        pick(control.camera.combo_source, "simulated")
        pick(control.camera.combo_scene, False)
        control.camera.connect_camera()
        for channel in (1, 2):
            control.lasers.rows[channel][2].setChecked(True)
        control.scan.chk_auto_galvo.setChecked(False)
        control.scan.spin_nangles.setValue(20)
        control.scan.spin_settle.setValue(0)
        control.scan.edit_out.setText(str(tmp_path / "scan.h5"))

        def scan():
            control.scan.start()
            until(lambda: control.scan.btn_acquire.isEnabled())
        scan()
        names = [layer.name for layer in viewer.layers]
        assert names == ["LSFT raw stack 532 nm", "LSFT raw stack 488 nm",
                         "LSFT Reconstruction 532 nm", "LSFT Reconstruction 488 nm"]
        volume = viewer.layers["LSFT Reconstruction 488 nm"]
        assert volume.colormap.name == "green" and str(volume.blending) == "additive"

        # All colours at once, or the chosen one.
        assert not recon.data.chk_colours.isHidden()
        assert "488 nm, 532 nm" in recon.data.chk_colours.text()
        recon.start()
        until(lambda: recon.btn_reconstruct.isEnabled())
        assert "in 2 colours" in messages[-1] and len(viewer.layers) == 6
        recon.data.chk_colours.setChecked(False)
        recon.start()
        until(lambda: recon.btn_reconstruct.isEnabled())
        assert len(viewer.layers) == 7

        # The files know that they belong together.
        viewer.layers.clear()
        assert recon.data.chk_colours.isHidden()
        from napari_lsft._reader import read_hdf5
        for name in ("scan_488nm.h5", "scan_532nm.h5"):
            data, about, _ = read_hdf5(str(tmp_path / name))[0]
            viewer.add_image(data, **about)
        assert len(recon.data._same_scan()) == 2

        # Unticked: all light at once, as one stack.
        viewer.layers.clear()
        control.scan.edit_out.setText("")
        control.scan.chk_reconstruct.setChecked(False)
        control.scan.chk_colours.setChecked(False)
        scan()
        assert [layer.name for layer in viewer.layers] == ["LSFT raw stack"]
        assert viewer.layers[0].metadata["laser"] == "532 nm + 488 nm"
    finally:
        control.stage.shutdown()
        control.camera.release()
