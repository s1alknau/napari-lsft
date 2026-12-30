"""Reconstruction of simulated scans with a known answer."""

import os
import sys

import numpy as np
import pytest

from napari_lsft._reconstruction import (FusionSettings, Optics, estimate_rotation_axis,
                                         gpu_name, normalize_intensity,
                                         reconstruct_volume)
from napari_lsft._devices.simulate import SimulatedRig, make_phantom

SHAPE = dict(n_x=16, size=48)


def scan(n=90, stop=360, **kwargs):
    rig = SimulatedRig(noise=0.005, **SHAPE, **kwargs)
    rig.laser_on(255)
    frames = []
    for _ in range(n):
        frames.append(rig.get_frame().astype(np.float32))
        rig.rotate(stop / n)
    return np.stack(frames)


def match(volume, truth=make_phantom(**SHAPE)):
    return np.corrcoef(volume.ravel(), truth.ravel())[0, 1]


def test_direct():
    data = scan()
    before = data.copy()
    info = {}
    vol = reconstruct_volume(data, 0, 360, info=info)
    assert vol.shape == (16, 48, 48) and vol.min() == 0 and vol.max() == 1
    assert match(vol) > 0.97 and match(vol) > match(vol[:, :, ::-1]) + 0.1
    assert info["method"] == "polar" and abs(info["axis_offset_px"] + 0.5) < 0.2
    assert np.array_equal(data, before)  # the raw stack is not touched
    # The other way round comes out mirrored.
    assert match(reconstruct_volume(data[::-1].copy(), 0, 360)) < match(vol) - 0.1


def test_axis_offset_tilt_and_wobble():
    data = scan(180, axis_offset=3.0, axis_tilt=0.1, wobble=1.5)
    ax = estimate_rotation_axis(data, 0, 360)
    assert abs(ax["offset"] - 2.5) < 0.4 and abs(ax["tilt"] - 0.1) < 0.03, ax
    info = {}
    plain = reconstruct_volume(data, 0, 360)
    fixed = reconstruct_volume(data, 0, 360, correct_wobble=True, info=info)
    assert match(fixed) > match(plain) + 0.005 and "wobble rms" in info["wobble"]


def test_only_the_frames_of_the_range():
    from napari_lsft._reconstruction import frames_between
    turns = 720, 0, 720  # one frame per degree, two turns
    assert frames_between(*turns, 0, 180) == (slice(0, 180), 0, 180)
    assert frames_between(*turns, 360, 540) == (slice(360, 540), 360, 540)  # not 0 to 180
    assert frames_between(*turns, 0, 720) == (slice(0, 720), 0, 720)
    assert frames_between(*turns, -90, 90) == (slice(0, 90), 0, 90)
    assert frames_between(*turns, 180, 0) == (slice(0, 180), 0, 180)
    frames, *_ = frames_between(*turns, 800, 900)
    assert frames.start == frames.stop
    frames, first, last = frames_between(270, 0, 360, 33.33, 200)  # 1.333 deg apart
    assert frames == slice(25, 150) and abs(first - 100 / 3) < 1e-9 and last == 200
    assert frames_between(360, 360, 0, 180, 360) == (slice(0, 180), 360, 180)  # backwards


@pytest.fixture(scope="module")
def two_turns():
    return scan(180, 720)


@pytest.mark.parametrize("first, last", [
    (0, 720), (360, 720), (100, 460), (0, 180), (400, 580), (0, 300), (30, 570)])
def test_any_part_of_several_turns(two_turns, first, last):
    from napari_lsft._reconstruction import frames_between
    frames, *angles = frames_between(180, 0, 720, first, last)
    info = {}
    volume = reconstruct_volume(two_turns[frames], *angles, correct_wobble=True, info=info)
    assert match(volume) > 0.99
    assert abs(info["axis_offset_px"] + 0.5) < 0.05


def test_a_second_turn_takes_noise_away():
    truth = scan(60, 720)
    noisy = truth + np.random.default_rng(0).normal(0, 0.1 * truth.max(), truth.shape)
    noisy = noisy.astype(np.float32)
    known = dict(auto_center=False, center_offset=-0.5)
    one = reconstruct_volume(noisy[:30], 0, 360, **known)
    both = reconstruct_volume(noisy, 0, 720, **known)
    assert match(both) > match(one) + 0.01


def test_normalize():
    data = scan()
    gain = 1 + 0.4 * np.sin(np.arange(90) / 7.0)
    even, _ = normalize_intensity(data * gain[:, None, None].astype(np.float32), -0.5, 0.0)
    ratio = even.sum(axis=(1, 2)) / data.sum(axis=(1, 2))
    assert ratio.std() / ratio.mean() < 0.3 * gain.std() / gain.mean()


def test_output_options():
    data = scan()
    assert reconstruct_volume(data, 0, 360, output_size=30).shape == (16, 30, 30)
    assert reconstruct_volume(data, 0, 360, downsample=0.5).shape == (8, 24, 24)
    # 16 * 0.6 = 9.6 rows: once a crash, the size was rounded in two ways.
    assert reconstruct_volume(data, 0, 360, downsample=0.6).shape == (10, 29, 29)
    soft = reconstruct_volume(data, 0, 360, pre_filter_sigma=1, post_filter_sigma=1)
    assert match(soft) > 0.8


def test_refuses_wrong_input():
    with pytest.raises(ValueError, match="3D stack"):
        reconstruct_volume(np.zeros((5, 5)))
    with pytest.raises(ValueError, match="at least 2"):
        reconstruct_volume(np.zeros((1, 5, 5)))


def test_progress_runs_from_start_to_end():
    seen = []
    reconstruct_volume(scan(), 0, 360, correct_wobble=True,
                       progress_callback=lambda i, n, text: seen.append((i, n, text)))
    values = [s[0] for s in seen]
    assert values == sorted(values) and seen[-1] == (1000, 1000, "Done")
    assert any("rotation axis" in s[2] for s in seen)


@pytest.mark.parametrize("device", ["cpu", "gpu"])
def test_fusion_sharpens(device):
    """With a thick sheet the fusion must beat the direct method."""
    if device == "gpu" and gpu_name() is None:
        pytest.skip("no usable GPU")
    data = scan(60, sheet_sigma=3.0)
    settings = fusion_settings(device)
    info = {}
    direct = reconstruct_volume(data, 0, 360)
    fused = reconstruct_volume(data, 0, 360, info=info, fusion=settings)
    assert info["device"].lower().startswith(device)
    assert 1 - match(fused) < 0.5 * (1 - match(direct)), (match(fused), match(direct))


def fusion_settings(device):
    return FusionSettings(sheet_fwhm_px=7.0, iterations=5, subsets=4, device=device)


@pytest.mark.parametrize("device", ["cpu", "gpu"])
def test_full_image_model(device):
    if device == "gpu" and gpu_name() is None:
        pytest.skip("no usable GPU")
    data = scan(40, sheet_sigma=3.0, wobble=1.0)
    direct = reconstruct_volume(data, 0, 360)
    info = {}
    settings = FusionSettings(
        sheet_fwhm_px=7.0, iterations=6, subsets=4, device=device,
        regularizer="hessian", background=True, scatter=True,
        register_views=True, accelerate=True,
        optics=Optics(det_blur_px=0.5, det_na=0.1, attenuation="auto",
                      sheet_rayleigh=80))
    fused = reconstruct_volume(data, 0, 360, fusion=settings, info=info)
    assert match(fused) > match(direct), (match(fused), match(direct))
    assert "mu" in info["attenuation"] and "scatter" in info


def test_cpu_and_gpu_give_the_same():
    if gpu_name() is None:
        pytest.skip("no usable GPU")
    data, volumes, infos = scan(24), {}, {"cpu": {}, "gpu": {}}
    for device, info in infos.items():
        volumes[device] = reconstruct_volume(data, 0, 360, info=info, fusion=FusionSettings(
            sheet_fwhm_px=5, iterations=3, subsets=4, device=device, regularizer="hessian",
            background=True, scatter=True, register_views=True, accelerate=True,
            optics=Optics(det_blur_px=1, det_na=0.2, attenuation="auto", sheet_rayleigh=60,
                          sheet_waist=5)))
    assert np.abs(volumes["cpu"] - volumes["gpu"]).max() < 0.01
    assert abs(infos["cpu"]["attenuation"]["mu"] - infos["gpu"]["attenuation"]["mu"]) < 1e-4


def test_sampler_spreads_as_it_reads():
    """``spread`` is the adjoint of ``read``: <read(a), b> == <a, spread(b)>."""
    from napari_lsft._reconstruction.backends import CpuBackend, GpuBackend, import_cupy
    rng = np.random.default_rng(1)
    ii, jj = rng.uniform(-2, 21, (2, 500)).astype(np.float32)  # also beyond the border
    a, b = rng.random((3, 20, 20), np.float32), rng.random((3, 500), np.float32)
    backends = [CpuBackend(2)] + ([GpuBackend(import_cupy())] if gpu_name() else [])
    for xp in backends:
        sampler = xp.sampler(20, xp.asarray(ii), xp.asarray(jj))
        spread = xp.zeros((3, 20, 20), np.float32)
        sampler.spread(xp.asarray(b), spread)
        read = xp.asnumpy(sampler.read(xp.asarray(a)))
        assert np.isclose((read * b).sum(), (a * xp.asnumpy(spread)).sum(), rtol=1e-4)


def test_fusion_stays_calm_with_few_views(monkeypatch):
    """A thin sheet and few views: far from the axis a subset hardly sees some
    voxels. Once those grew to a million times the sample's brightness."""
    from napari_lsft._reconstruction import fusion_core
    peaks, run_pass = [], fusion_core._Slab.run_pass

    def watched(slab):
        run_pass(slab)
        peaks.append(float(slab.f.max()))
    monkeypatch.setattr(fusion_core._Slab, "run_pass", watched)
    vol = reconstruct_volume(scan(60), 0, 360, fusion=FusionSettings(
        sheet_fwhm_px=2.4, iterations=15, device="cpu"))
    assert max(peaks) < 3 * peaks[0]
    assert match(vol) > 0.9


def test_objective_blur_keeps_the_outermost_rows():
    """Once they went black: light blurred out of the image was not counted."""
    rig = SimulatedRig(n_x=28, size=48, noise=0.005, det_sigma=1.5, sheet_sigma=3.0)
    rig.laser_on(255)
    frames = []
    for _ in range(45):
        # The camera sees the middle of a longer sample, as in reality.
        frames.append(rig.get_frame()[6:-6].astype(np.float32))
        rig.rotate(8)
    truth = make_phantom(28, 48)[6:-6]
    vol = {blur: reconstruct_volume(np.stack(frames), 0, 360, fusion=FusionSettings(
        sheet_fwhm_px=7.0, iterations=8, subsets=4, device="cpu",
        optics=Optics(det_blur_px=blur))) for blur in (0.0, 1.5)}
    rows = vol[1.5].mean(axis=(1, 2)) / truth.mean(axis=(1, 2))
    assert np.all(np.abs(rows / np.median(rows) - 1) < 0.25), rows
    assert match(vol[1.5], truth) > match(vol[0.0], truth)


@pytest.mark.parametrize("error, restart", [
    ("CUDA_ERROR_ILLEGAL_ADDRESS: an illegal memory access", True),
    ("Out of memory allocating 512 bytes", False)])
def test_gpu_error_says_what_to_do(monkeypatch, error, restart):
    from napari_lsft._reconstruction import fusion

    def fail(*args, **kwargs):
        raise RuntimeError(error)
    monkeypatch.setattr(fusion, "import_cupy", lambda: object())
    monkeypatch.setattr(fusion, "GpuBackend", lambda cp: cp)
    monkeypatch.setattr(fusion, "fuse_slabs", fail)
    with pytest.raises(RuntimeError, match="GPU fusion failed") as caught:
        reconstruct_volume(scan(20), 0, 360, fusion=fusion_settings("gpu"))
    assert ("until this program is restarted" in str(caught.value)) == restart


def crash_first(monkeypatch, times, code):
    """Let the fusion's process end like after a GPU crash, ``times`` times."""
    from napari_lsft._reconstruction import own_process
    real, starts = own_process._command, []

    def command(folder):
        starts.append(1)
        return ([sys.executable, "-c", code] if len(starts) <= times else real(folder))
    monkeypatch.setattr(own_process, "_command", command)
    return starts


LOST = "import json, os; print(json.dumps({'error': 'ILLEGAL_ADDRESS'}), flush=True); os._exit(3)"
DIED = "import os; os.abort()"  # no word, no exit code of ours


def test_own_process_gives_the_same():
    data, settings = scan(30), fusion_settings("cpu")
    seen, infos = [], ({}, {})
    here = reconstruct_volume(data, 0, 360, fusion=settings, info=infos[0])
    there = reconstruct_volume(data, 0, 360, fusion=settings, info=infos[1], own_process=True,
                               progress_callback=lambda i, n, text: seen.append(text))
    assert np.array_equal(here, there) and infos[0] == infos[1]
    assert any(text.startswith("Multi-view fusion, step:") for text in seen)


@pytest.mark.parametrize("code", [LOST, DIED])
def test_second_try_after_a_gpu_crash(monkeypatch, code):
    starts = crash_first(monkeypatch, 1, code)
    info, seen = {}, []
    vol = reconstruct_volume(scan(30), 0, 360, fusion=fusion_settings("cpu"), info=info,
                             own_process=True,
                             progress_callback=lambda i, n, text: seen.append(text))
    assert len(starts) == 2 and match(vol) > 0.9
    assert "second try" in info["device"] and any("again after" in t for t in seen)


def test_leftovers_of_killed_programs_are_removed(monkeypatch, tmp_path):
    from napari_lsft._reconstruction import own_process
    monkeypatch.setattr(own_process.tempfile, "gettempdir", lambda: str(tmp_path))
    dead, alive = tmp_path / "napari-lsft-999999999-a", tmp_path / f"napari-lsft-{os.getpid()}-b"
    other = tmp_path / "napari-lsft-notes"
    for folder in (dead, alive, other):
        folder.mkdir()
    own_process._remove_leftovers()
    assert not dead.exists() and alive.exists() and other.exists()


def test_gives_up_after_two_gpu_crashes(monkeypatch):
    starts = crash_first(monkeypatch, 9, LOST)
    with pytest.raises(RuntimeError, match="crashed twice .ILLEGAL_ADDRESS"):
        reconstruct_volume(scan(30), 0, 360, fusion=fusion_settings("cpu"), own_process=True)
    assert len(starts) == 2


def test_other_errors_are_not_tried_again(monkeypatch):
    starts = crash_first(monkeypatch, 9, "raise ValueError('what is wrong')")
    with pytest.raises(RuntimeError, match="what is wrong"):
        reconstruct_volume(scan(30), 0, 360, fusion=fusion_settings("cpu"), own_process=True)
    assert len(starts) == 1


def test_settings_follow_the_downsampling():
    """Everything is given in full-resolution pixels, whatever the size."""
    half = FusionSettings(sheet_fwhm_px=8, optics=Optics(
        det_blur_px=2, det_na=0.2, attenuation=0.01, sheet_rayleigh=100,
        sheet_waist=-30)).scaled(0.5)
    assert half.sheet_fwhm_px == 4
    assert half.optics == Optics(det_blur_px=1, det_na=0.2, attenuation=0.02,
                                 sheet_rayleigh=50, sheet_waist=-15)
    assert Optics(attenuation="auto").scaled(0.5).attenuation == "auto"


@pytest.mark.parametrize("downsample", [1.0, 0.5, 0.6])
def test_axis_in_full_pixels_at_any_size(downsample):
    data = scan(180, axis_offset=3.0, axis_tilt=0.1)
    info = {}
    found = reconstruct_volume(data, 0, 360, downsample=downsample, info=info)
    # 3 px from the centre of the pixels, which is at -0.5 here.
    assert abs(info["axis_offset_px"] - 2.5) < 0.3, info
    assert abs(info["axis_tilt_px_per_row"] - 0.1) < 0.03, info
    given = reconstruct_volume(data, 0, 360, downsample=downsample, auto_center=False,
                               center_offset=2.5, axis_tilt=0.1, info=info)
    assert abs(info["axis_offset_px"] - 2.5) < 1e-6
    assert match(given, found) > 0.99


def test_settings_are_checked():
    with pytest.raises(ValueError, match="device"):
        FusionSettings(device="tpu")


def _tube(shape=(60, 96, 96)):
    """A filled capillary with a brighter wall, and a little noise."""
    y, z = np.mgrid[:shape[1], :shape[2]] - (shape[1] - 1) / 2
    r = np.hypot(y, z)
    section = np.where(r < 34, 0.05, 0.0) + np.where(abs(r - 35) < 1.5, 0.15, 0.0)
    noise = np.random.default_rng(0).normal(0, 0.004, shape)
    return np.clip(section + noise, 0, 1).astype(np.float32)


def test_display_limits_do_not_overexpose_beads():
    """Few voxels, but the brightest ones: the tube must not set the white."""
    from napari_lsft._reconstruction import display_limits

    volume = _tube()
    for k in range(12):
        x, a = 5 + 4 * k, 2 * np.pi * k / 12
        y, z = int(48 + 20 * np.cos(a)), int(48 + 20 * np.sin(a))
        volume[x:x + 3, y:y + 3, z:z + 3] = 0.8
    lo, hi = display_limits(volume)
    assert 0 < lo < 0.15  # the wall stays visible
    assert 0.7 < hi < 0.81


def test_display_limits_ignore_single_hot_voxels():
    from napari_lsft._reconstruction import display_limits

    volume = _tube()
    expected = display_limits(volume)
    volume[10, 40, 40] = volume[30, 50, 60] = 1.0
    np.testing.assert_allclose(display_limits(volume), expected, atol=0.02)
