"""
The simulated test scene: where things are, how they focus, and that a scan
of the capillary reconstructs into the sample that is in it.

Runnable with pytest or directly:  python test_scene.py
"""

import numpy as np

from napari_lsft._acquire import acquire_stack
from napari_lsft._devices.camera import make_frame_source
from napari_lsft._devices.scene import FIELD_PX, PX_UM, SceneRig
from napari_lsft._devices.stage import SimulatedStage, autofocus


def rig_on_stage():
    rig = make_frame_source("simulated", scene=True, noise=0.0)
    rig.laser_on(255)
    rig.stage = SimulatedStage(speed_um_s=1e6).connect()
    return rig, rig.stage


def test_moves_and_landmarks():
    rig, st = rig_on_stage()
    for name, pos in rig.landmarks.items():  # all within the default limits
        st.move_to(**pos, Z=30)
        assert rig.get_frame().max() > 10000, name
    # X + looks further right, Y + further up: the scene moves the other way.
    st.move_to(X=-1400, Y=1400, Z=10)
    a = rig.get_frame().astype(float)
    st.move_to(X=-1400 + 10 * PX_UM, Y=1400 + 5 * PX_UM)
    b = rig.get_frame().astype(float)
    assert np.abs(b[5:, :-10] - a[:-5, 10:]).max() < 5
    # Nothing outside the scene, and no light without the laser.
    assert rig.render(9000, 9000).max() == 0
    rig.laser_off()
    assert rig.get_frame().max() == 0


def test_every_object_has_its_focus():
    rig, st = rig_on_stage()
    for name, z in (("Grid 100 µm", 10), ("Star target", 40), ("Polyp", 30),
                    ("Line widths", 0)):
        st.move_to(**rig.landmarks[name], Z=20)
        best, _, _ = autofocus(st, rig.get_frame, 50, 5, settle=0)
        assert abs(best - z) < 3, (name, best)


def test_scan_reconstructs():
    from napari_lsft._reconstruction import reconstruct_volume
    rig, st = rig_on_stage()
    st.move_to(**rig.landmarks["Polyp"], Z=30)
    stack = acquire_stack(rig, rig, n_angles=90, angle_stop=180, settle=0, auto_galvo=False,
                          laser_lines={1: 255})
    assert stack.shape == (90, FIELD_PX, FIELD_PX)
    rows = slice(100, 160, 6)
    vol = reconstruct_volume(stack[:, rows], angle_start=0, angle_stop=180)
    offs = (np.arange(FIELD_PX) - (FIELD_PX - 1) / 2) * PX_UM
    rig.zero_rotation()
    truth = rig.section(-offs[rows][:, None, None], offs[None, :, None],
                        offs[None, None, :])

    def match(v):
        return np.corrcoef(v.ravel(), truth.ravel())[0, 1]
    right, mirrored = match(vol), match(vol[:, :, ::-1])
    assert right > 0.8 and right > mirrored + 0.1, (right, mirrored)
    return right, mirrored


def test_wobble_is_not_shape():
    """Samples beside the axis or bent must not be taken for a wobble."""
    from napari_lsft._reconstruction import estimate_wobble
    from napari_lsft._devices.simulate import SimulatedRig
    rig, st = rig_on_stage()
    for name in ("Polyp", "Larva"):
        st.move_to(**rig.landmarks[name], Z=30)
        rig.zero_rotation()
        frames = [rig.get_frame()]
        for _ in range(119):
            rig.rotate(3)
            frames.append(rig.get_frame())
        frames = np.stack(frames)
        for n, stop in ((120, 360), (60, 180)):
            w = estimate_wobble(frames[:n], 0, stop)
            assert w["applied"] and w["rms"] < 0.4, (name, stop, w["rms"])
        assert not estimate_wobble(frames[:30], 0, 90)["applied"]

    # A real one is still found.
    rig = SimulatedRig(wobble=2.0)
    rig.laser_on(255)
    frames, truth = [], []
    for i in range(180):
        frames.append(rig.get_frame())
        truth.append(rig.wobble_at(2 * i)[0])
        rig.rotate(2)
    err = estimate_wobble(np.stack(frames), 0, 360)["shifts"] - truth
    assert np.std(truth) > 1.3 and np.std(err) < 0.3, np.std(err)


def test_axis_ignores_empty_rows():
    """Rows with nothing but noise must not pull the axis line around."""
    from napari_lsft._reconstruction import estimate_rotation_axis
    y = np.arange(200.0)
    rng = np.random.default_rng(0)
    for _ in range(5):
        frames = np.zeros((90, 64, 200))
        for x in range(20, 45):  # the sample; its axis is at 92 + 0.05 * (x - 31.5)
            for r, h in ((-30, 1.0), (12, 0.7), (37, 0.4)):
                a = 92 + 0.05 * (x - 31.5)
                frames[0, x] += h * np.exp(-((y - a - r) / 4) ** 2)
                frames[-1, x] += h * np.exp(-((y - a + r) / 4) ** 2)
        ax = estimate_rotation_axis(frames + rng.normal(0, 0.03, frames.shape), 0, 180)
        for x in (20, 44):  # half a pixel at both ends of the sample
            at = 100 + ax["offset"] + ax["tilt"] * (x - 31.5)
            assert abs(at - 92 - 0.05 * (x - 31.5)) < 0.5, ax
        assert not ax["warning"]
        ax = estimate_rotation_axis(rng.normal(0, 0.03, frames.shape), 0, 180)
        assert ax["warning"], ax


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            print("ok", name, fn() or "")


def test_nothing_stands_at_the_edge_of_a_scan():
    """A coordinate cross reached one column into the image; in the volume
    that became a dashed ring around the capillary."""
    rig = SceneRig(noise=0)
    for y in (0.0, 1400.0, -1400.0):
        image = rig.render(0.0, y, 30.0)
        assert image[:, :3].max() < 0.01 and image[:, -3:].max() < 0.01
