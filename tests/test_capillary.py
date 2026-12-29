"""Finding and removing the capillary in made-up and simulated volumes."""

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter

from napari_lsft._reconstruction import (
    cuts_the_sample, find_capillary, reconstruct_volume, remove_capillary)

RADIUS = 50


def tube(wall=0.18, filling=0.06, sample_at=6.0, noise=0.02):
    """A tilted capillary off the middle with a hollow, bright sample in it."""
    rng, n = np.random.default_rng(1), 160
    y = np.arange(n, dtype=float)
    out = np.zeros((40, n, n), np.float32)
    for i in range(40):
        cy, cz = 82 + 0.05 * (i - 19.5), 75 - 0.03 * (i - 19.5)
        r = np.hypot(y[:, None] - cy, y[None] - cz)
        body = np.hypot(y[:, None] - cy - sample_at, y[None] - cz)
        out[i] = gaussian_filter(filling * (r < RADIUS) + wall * ((r > RADIUS) & (r < 56))
                                 + 0.9 * np.exp(-((body - 18) / 3) ** 2), 1.2)
    out += rng.normal(0, noise, out.shape)
    out[:, np.hypot(y[:, None] - 79.5, y[None] - 79.5) > 79] = 0  # not covered
    return np.clip(out, 0, None)


@pytest.mark.parametrize("case", [
    {}, {"noise": 0.1},
    {"sample_at": 30.0},                 # the sample touches the wall
    {"wall": 0.0, "filling": 0.1},       # a dark wall around a glowing filling
])
def test_finds_it(case):
    volume = tube(**case)
    found = find_capillary(volume)
    assert RADIUS - 5 < found.radius < RADIUS + 1
    assert np.allclose(found.centre, (82, 75), atol=0.7)
    assert np.allclose(found.tilt, (0.05, -0.03), atol=0.015)
    assert not cuts_the_sample(volume, found)


def test_leaves_the_sample_alone():
    volume = tube(wall=0, filling=0)
    found = find_capillary(volume)
    assert found is None or cuts_the_sample(volume, found)
    assert find_capillary(np.random.default_rng(0).random((20, 80, 80))) is None


@pytest.mark.parametrize("y", [0.0, 1400.0])
def test_polyp_and_larva(y):
    from napari_lsft._devices.scene import PX_UM, R_CAP, SceneRig
    rig, frames = SceneRig(), []
    rig.laser_on(128)
    for _ in range(120):
        image = rig.render(0.0, y, 30.0)
        frames.append(image[::4])
        rig.rotate(3)
    volume = reconstruct_volume(np.stack(frames).astype(np.float32), 0, 360)
    found = find_capillary(volume)
    wall = (R_CAP - 12) / PX_UM  # its middle
    assert wall - 7 < found.radius < wall
    assert not cuts_the_sample(volume, found)
    left = remove_capillary(volume, found)
    at = np.arange(volume.shape[1]) - (volume.shape[1] - 1) / 2
    r = np.hypot(at[:, None], at[None])
    assert left[:, r > wall].max() == 0
    assert np.array_equal(left[:, r < wall - 9], volume[:, r < wall - 9])


def test_beads_in_a_bright_wall():
    """Far fewer voxels than the wall, which must not pass for the sample."""
    volume = tube(sample_at=1000.0)  # only the capillary
    for k in range(8):
        a = 2 * np.pi * k / 8
        y, z = int(82 + 30 * np.cos(a)), int(75 + 30 * np.sin(a))
        volume[4 * k + 2:4 * k + 7, y - 2:y + 3, z - 2:z + 3] = 0.9
    found = find_capillary(volume)
    assert RADIUS - 5 < found.radius < RADIUS + 1
    assert not cuts_the_sample(volume, found)
