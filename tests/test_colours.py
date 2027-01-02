"""A scan with several laser lines: one image per line at every angle, volumes
that fit together."""

import numpy as np
import pytest

from napari_lsft._acquire import acquire_stack
from napari_lsft._devices.scene import ALL, RED, REST, SceneRig
from napari_lsft._devices.simulate import SimulatedRig
from napari_lsft._reconstruction import (
    ColourShift, FusionSettings, reconstruct_colours, reconstruct_volume, volume,
)
from napari_lsft._reconstruction.colours import (
    measure_colour_shift, measure_colour_shifts, straighten_colour,
)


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


def lens(stack, along, across, size=0.0):
    """The frames as an objective shows them that shifts this colour."""
    from scipy.ndimage import affine_transform
    centre, grow = (np.array(stack.shape[1:]) - 1) / 2, 1 / (1 + size)
    start = centre - grow * (centre + [along, across])
    return np.stack([affine_transform(f.astype(float), [grow, grow], start, order=3,
                                      mode="nearest") for f in stack])


NOISE = iter(range(1000, 2000))


def turn(rig, channel, n=40):
    # Noise of its own in every scan: the same in two would be a shared structure.
    rig._rng = np.random.default_rng(next(NOISE))
    rig.laser_on(200, channel)
    return acquire_stack(rig, rig, n, 0, 360, laser_lines={channel: 200}, settle=0,
                         auto_galvo=False)


@pytest.mark.parametrize("along, across, size", [(1.3, -0.8, 0), (-2.4, 1.5, 0), (0.6, 0.3, 0.015)])
def test_the_lens_error_between_colours_is_found(along, across, size):
    first, other = turn(SceneRig(seed=0), 1), turn(SceneRig(seed=0), 2 if not size else 1)
    shifted = lens(other, along, across, size)
    found = measure_colour_shift(first, shifted, 0, 360)
    assert abs(found.along - along) < 0.2 and abs(found.across - across) < 0.15
    assert abs(found.size - size) < 0.003
    # And taken out: the frames are what they were.
    back = straighten_colour(shifted, ColourShift(along, across, size))
    inside = np.s_[:, 10:-10, 10:-10]
    before, after = (np.abs(s[inside] - other[inside]).mean() for s in (shifted, back))
    assert after < 0.8 * before


def test_a_shift_along_is_not_guessed():
    """Two samples with nothing in common: their difference is no lens error."""
    def rig(seed):
        return SimulatedRig(n_x=100, size=60, seed=seed)
    found = measure_colour_shift(turn(rig(0), 1, 40), lens(turn(rig(1), 1, 40), 0, 1.0), 0, 360)
    assert found.along is None and abs(found.across - 1.0) < 0.15
    assert "along not measurable" in str(found)


@pytest.fixture(scope="module")
def beads():
    """Scans of the beads: 405 and 532 nm show different ones, 488 nm all."""
    from types import SimpleNamespace

    def scan(channel):
        rig = SceneRig(seed=0)
        rig.stage = SimpleNamespace(position=lambda: {"X": 0.0, "Y": -1400.0, "Z": 30.0})
        return turn(rig, channel, 72)
    return scan(4), scan(1), scan(2)


@pytest.mark.parametrize("size", [0.0, 0.01])
def test_a_colour_is_measured_over_a_third_one(beads, size):
    violet, blue, green = beads
    blue, green = lens(blue, 1.2, -0.7, size), lens(green, -1.6, 0.9)
    assert measure_colour_shift(violet, green, 0, 360).along is None
    for stacks, at in (((violet, blue, green), 2), ((violet, green, blue), 1)):
        found = measure_colour_shifts(stacks, 0, 360)
        other, middle = found[at], found[3 - at]
        assert abs(other.along + 1.6) < 0.25 and abs(other.across - 0.9) < 0.2
        assert abs(other.size) < 0.003 and other.via == 3 - at
        assert abs(middle.along - 1.2) < 0.2 and middle.via is None
    # Nothing in between: said, not guessed.
    alone = measure_colour_shifts((violet, green), 0, 360)[1]
    assert alone.along is None and alone.via is None


def test_shifts_add_up():
    """One lens error after the other is the same as both together."""
    first, second = ColourShift(1.2, -0.7, 0.01), ColourShift(-0.4, 2.0, -0.02)
    both = first.then(second, via=1)
    at = np.array([30.0, -50.0])

    def seen(shift, p):
        return (1 + shift.size) * p + [shift.along, shift.across]
    assert np.allclose(seen(both, at), seen(second, seen(first, at)))


def test_colours_are_laid_on_each_other():
    rig = SimulatedRig(n_x=64, size=48, wobble=0.8)
    stack = turn(rig, 1, 48)
    shifted, infos = lens(stack, 1.5, -1.0), [{}, {}]
    how = dict(angle_start=0, angle_stop=360, correct_wobble=True)

    def alike(shifts, infos=None):
        a, b = reconstruct_colours([stack, shifted], infos, colour_shifts=shifts, **how)
        return np.corrcoef(a.ravel(), b.ravel())[0, 1]
    by_hand = alike([ColourShift(), ColourShift(1.5, -1.0)])
    assert alike(None) < 0.98 < 0.995 < alike("auto", infos)
    assert by_hand > 0.995
    assert abs(infos[1]["colour_shift"].across + 1.0) < 0.15


def test_views_get_the_same_position_in_every_colour():
    rig = SimulatedRig(n_x=24, size=40, wobble=1.0, sheet_sigma=2.0)
    bright = turn(rig, 1, 40)
    dim = np.clip(bright * 0.05 + 800 + np.random.default_rng(0).normal(0, 200, bright.shape),
                  0, None)
    fusion = FusionSettings(sheet_fwhm_px=4.7, iterations=5, subsets=4, device="cpu",
                            register_views=True)
    used, original = [], volume.reconstruct_volume

    def spy(*args, **kwargs):
        used.append(kwargs["fusion"])
        return original(*args, **kwargs)
    volume.reconstruct_volume = spy
    try:
        steps = []
        out = reconstruct_colours([bright, dim], None, lambda *a: steps.append(a), fusion=fusion,
                                  angle_start=0, angle_stop=360, correct_wobble=True)
    finally:
        volume.reconstruct_volume = original
    assert [f.register_views for f in used] == [True, False, False] and len(out) == 2
    assert used[1].view_shifts is used[2].view_shifts
    assert np.abs(used[1].view_shifts[1]).max() > 0.1
    done = [s[0] / s[1] for s in steps]
    assert done == sorted(done) and done[-1] == 1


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
        control.scan.spin_nangles.setValue(20)
        control.scan.spin_settle.setValue(0)
        control.scan.edit_out.setText(str(tmp_path / "scan.h5"))

        viewer.add_image(np.zeros((9, 9)), name="LSFT live")

        def scan():
            control.scan.start()
            until(lambda: control.scan.btn_acquire.isEnabled())
        scan()
        # At another angle than the stack's frame: not on top of it.
        assert not viewer.layers["LSFT live"].visible
        viewer.layers.remove("LSFT live")

        def with_capillary():
            return [layer.name for layer in viewer.layers if "without" not in layer.name]
        names = with_capillary()
        assert names == ["LSFT raw stack 532 nm", "LSFT raw stack 488 nm",
                         "LSFT Reconstruction 532 nm", "LSFT Reconstruction 488 nm"]
        volume = viewer.layers["LSFT Reconstruction 488 nm"]
        assert volume.colormap.name == "green" and str(volume.blending) == "additive"

        # All colours at once, or the chosen one.
        assert not recon.data.chk_colours.isHidden()
        assert "488 nm, 532 nm" in recon.data.chk_colours.text()
        recon.start()
        until(lambda: recon.btn_reconstruct.isEnabled())
        assert "in 2 colours" in messages[-1] and len(with_capillary()) == 6
        # What was measured can be seen, and changed by hand.
        along, across, size = recon.colours.rows["532 nm"]
        assert not recon.colours.isHidden() and not across.isEnabled()
        assert abs(across.value()) < 0.3 and "532 nm against 488 nm" in messages[-1]
        recon.colours.chk_auto.setChecked(False)
        across.setValue(1.25)
        size.setValue(0.5)
        by_hand = recon.colours.shifts()[1]
        assert across.isEnabled() and by_hand.across == 1.25 and by_hand.size == 0.005
        recon.colours.chk_auto.setChecked(True)
        recon.data.chk_colours.setChecked(False)
        assert recon.colours.isHidden()
        recon.start()
        until(lambda: recon.btn_reconstruct.isEnabled())
        assert len(with_capillary()) == 7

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
