"""From a raw stack to a volume, step by step."""

import concurrent.futures
from typing import Optional

import numpy as np
from scipy.ndimage import gaussian_filter, gaussian_filter1d
from scipy.ndimage import shift as nd_shift

from .axis import estimate_rotation_axis
from .common import angles_rad
from .corrections import estimate_wobble, normalize_intensity
from .direct import reconstruct_slice
from .fusion import fuse_volume
from .own_process import fuse_in_own_process
from .progress import Progress
from .settings import FusionSettings


def reconstruct_volume(
    data: np.ndarray,
    angle_start: float = 0.0,
    angle_stop: float = 180.0,
    center_offset: float = 0.0,
    auto_center: bool = True,
    output_size: Optional[int] = None,
    downsample: float = 1.0,
    interpolation_order: int = 3,
    pre_filter_sigma: float = 0.0,
    post_filter_sigma: float = 0.0,
    n_workers: int = 4,
    progress_callback=None,
    axis_tilt: float = 0.0,
    correct_wobble: bool = False,
    normalize: bool = False,
    reverse_rotation: bool = False,
    fusion: Optional[FusionSettings] = None,
    info: Optional[dict] = None,
    own_process: bool = False,
) -> np.ndarray:
    """
    Reconstruct 3D volume from rotational light-sheet data.

    Parameters
    ----------
    data : np.ndarray
        Input data of shape (n_angles, n_x, n_y_lab).
    angle_start, angle_stop : float
        Scan range in degrees, stop excluded. A full turn (360) is better
        than a half: every point is seen twice, the axis can be found from
        many opposite pairs, and the wobble estimate has more to work with.
    center_offset : float
        Manual axis offset in pixels (used when ``auto_center`` is off).
    auto_center : bool
        Find the axis offset *and tilt* from the data
        (:func:`estimate_rotation_axis`).
    axis_tilt : float
        Manual axis tilt, pixels per row (used when ``auto_center`` is off).
    correct_wobble : bool
        Shift each frame to cancel the sample's movement against the axis
        (:func:`estimate_wobble`).
    normalize : bool
        Even out frame brightness using the axis line
        (:func:`normalize_intensity`).
    reverse_rotation : bool
        The stage turns the other way than positive angles assume. Wrong here
        mirrors the volume -- check once with an asymmetric sample.
    fusion : FusionSettings, optional
        Without: every frame is mapped as an infinitely thin section (fast).
        With: multi-view fusion, started from that result; it models the
        sheet's thickness and combines all angles. Sharper than the sheet,
        much slower (see :class:`FusionSettings`).
    output_size : int, optional
        Output YZ slice size. Defaults to n_y_lab.
    downsample : float
        Downsample factor (< 1 reduces resolution for speed). Everything
        else given or reported in pixels means full-resolution pixels and is
        converted here -- except ``output_size`` and the two filter sigmas,
        which are in pixels of the smaller frames and volume.
    interpolation_order : int
        Spline order for interpolation (1=linear, 3=cubic).
    pre_filter_sigma : float
        Gaussian pre-filter sigma on sinograms (0 = off).
    post_filter_sigma : float
        Gaussian post-filter sigma on reconstructed volume (0 = off).
    n_workers : int
        Number of parallel threads.
    progress_callback : callable, optional
        Called with ``(value, 1000, text)``, or ``(value, 1000)`` if it takes
        two arguments.
    info : dict, optional
        Filled with what was found and done: axis offset and tilt, the
        wobble and normalisation reports, the method and device.
    own_process : bool
        Run the fusion in a process of its own and once more if the GPU
        crashes; without, such a crash blocks the GPU for the whole program.

    Returns
    -------
    np.ndarray
        Reconstructed volume of shape (n_x, output_size, output_size)
        representing (X, Y_sample, Z_sample), scaled to 0..1.
    """
    data = np.asarray(data, dtype=np.float32)
    _check_shape(data)
    report = info if info is not None else {}

    scale = 1.0  # of a pixel's coordinates, by the rounded size of the frames
    if downsample < 1.0:
        from skimage.transform import rescale
        full_x, full_y = data.shape[1:]
        data = np.stack([
            rescale(frame, downsample, anti_aliasing=True, preserve_range=True)
            for frame in data
        ]).astype(np.float32)
        scale = data.shape[2] / full_y
        # Pixels are counted by their centres, which move when they grow.
        center_offset = _offset_in_smaller_pixels(center_offset, scale)
        # Pixels per row: the same, but for the rounding of the two sizes.
        axis_tilt *= scale / (data.shape[1] / full_x)
    else:
        data = data.copy()
    n_angles, n_x, n_y = data.shape
    angles = angles_rad(n_angles, angle_start, angle_stop)
    steps = Progress(progress_callback,
                     _shares_of_time(auto_center, correct_wobble, normalize, fusion))

    data, offset, tilt = _correct_frames(
        data, angle_start, angle_stop, float(center_offset), float(axis_tilt),
        auto_center, correct_wobble, normalize, steps, report, scale)

    if pre_filter_sigma > 0:
        data = gaussian_filter1d(data, pre_filter_sigma, axis=2)

    # Slice by slice in parallel, each with its own axis position.
    size = n_y if output_size is None else output_size
    volume = np.zeros((n_x, size, size), dtype=np.float32)

    def one_slice(ix):
        axis_at = offset + tilt * (ix - (n_x - 1) / 2.0)
        return ix, reconstruct_slice(data[:, ix, :], angles, size, axis_at,
                                     interpolation_order, reverse_rotation)

    report["method"] = "polar"
    show = steps.step("polar", "Direct reconstruction"
                      + (" (start for fusion)" if fusion else "") + ", slice")
    with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as executor:
        jobs = [executor.submit(one_slice, ix) for ix in range(n_x)]
        for done, job in enumerate(concurrent.futures.as_completed(jobs), 1):
            ix, volume[ix] = job.result()
            show(done, n_x)

    if fusion:
        report["method"] = (
            f"fusion, sheet FWHM {float(fusion.sheet_fwhm_px):.1f} px, {fusion.iterations} passes, "
            f"TV {fusion.smoothing:g}{', accelerated' if fusion.accelerate else ''}")

        def callbacks(again=False):
            note = " again after a GPU crash" if again else ""
            return dict(
                progress_callback=steps.step(
                    "fusion", f"Multi-view fusion{note}, step", announce=again),
                estimate_callback=steps.step(
                    "attenuation", f"Estimating tissue attenuation{note}, test", announce=False))
        job = (
            data, angles, offset, tilt,
            float(fusion.sheet_fwhm_px) * scale / 2.3548, volume,
            fusion.scaled(scale), report, reverse_rotation, n_workers, scale)
        volume = (fuse_in_own_process(callbacks, *job) if own_process
                  else fuse_volume(*job, **callbacks()))

    if post_filter_sigma > 0:
        volume = gaussian_filter(volume, sigma=post_filter_sigma)

    # Scale to [0, 1] by the maximum, clipping nothing: a sample often fills
    # only a few percent of the volume, so a cut at a percentile of all voxels
    # flattens the sample's own bright structures.
    volume = np.clip(volume, 0, None)
    top = float(volume.max())
    if top > 0:
        volume = volume / top
    steps.done()
    return volume


def _offset_in_smaller_pixels(offset: float, scale: float) -> float:
    """The axis offset in frames made ``scale`` times smaller."""
    return offset * scale - (1.0 - scale) / 2.0


def _offset_in_full_pixels(offset: float, scale: float) -> float:
    """The way back."""
    return (offset + (1.0 - scale) / 2.0) / scale


def _check_shape(data: np.ndarray) -> None:
    if data.ndim != 3:
        raise ValueError(
            f"Reconstruction expects a 3D stack (n_angles, n_x, n_y_lab), "
            f"but got a {data.ndim}D array of shape {data.shape}."
        )
    if data.shape[0] < 2:
        raise ValueError(
            f"Reconstruction needs at least 2 rotation angles, but the first "
            f"axis has size {data.shape[0]} (input shape {data.shape}). The rotation "
            f"angle must be the FIRST axis: (n_angles, n_x, n_y_lab). If your "
            f"stack has the angle on another axis, transpose it; if you selected "
            f"a single frame or a reconstructed volume, pick the rotational "
            f"stack layer instead."
        )


def _shares_of_time(auto_center, correct_wobble, normalize, fusion) -> dict:
    """Each step's rough share of the time, for the progress bar."""
    shares = {}
    if auto_center:
        shares["axis"] = 1.0
    if correct_wobble:
        shares["wobble"] = 2.0
    if normalize:
        shares["normalize"] = 0.5
    shares["polar"] = 5.0 if fusion else 95.0
    if fusion and fusion.optics.attenuation == "auto":
        shares["attenuation"] = 15.0
    if fusion:
        shares["fusion"] = 75.0
    return shares


def _correct_frames(data, angle_start, angle_stop, offset, tilt, auto_center,
                    correct_wobble, normalize, steps: Progress, report: dict,
                    scale: float = 1.0):
    """Find the axis, take out wobble and brightness changes: ``(data,
    offset, tilt)``. Changes ``data``. ``scale``: how much smaller the frames
    were made; what goes into ``report`` is in full-resolution pixels."""
    def find_axis(remark=""):
        ax = estimate_rotation_axis(data, angle_start, angle_stop)
        report["axis_method"] = ax["method"] + remark
        report["axis_warning"] = ax["warning"]
        return float(ax["offset"]), float(ax["tilt"])

    if auto_center:
        steps.step("axis", "Finding the rotation axis")
        offset, tilt = find_axis()

    if correct_wobble:
        steps.step("wobble", "Measuring wobble")
        wobble = estimate_wobble(data, angle_start, angle_stop, scale=scale)
        report["wobble"] = wobble["info"]
        if wobble["applied"]:
            for i, s in enumerate(wobble["shifts"]):
                if abs(s) > 1e-3:
                    data[i] = nd_shift(data[i], (0.0, -s), order=1, mode="nearest")
            report["wobble_shifts_px"] = wobble["shifts"] / scale
            if auto_center:  # once more, on the corrected frames
                offset, tilt = find_axis(" (after wobble)")

    if normalize:
        steps.step("normalize", "Evening out brightness")
        data, evened = normalize_intensity(data, offset, tilt)
        report["normalize"] = evened["info"]

    report["axis_offset_px"] = _offset_in_full_pixels(offset, scale)
    report["axis_tilt_px_per_row"] = tilt
    return data, offset, tilt


def display_limits(volume):
    """Contrast limits that show the sample and keep the noise dark.

    Splits the voxels into background and sample (Otsu); black is just above
    the background's noise, white the sample's brightest 0.5 %. Beads and
    other small bright spots are too few voxels to count there, but the 3D
    view shows the brightest voxel along each line of sight: so white is at
    least the brightest 0.5 % of such a view. For display only -- the volume
    itself is not changed.
    """
    from skimage.filters import threshold_otsu

    v = volume[volume > 0]
    if v.size < 2 or v.min() == v.max():
        return 0.0, 1.0
    t = threshold_otsu(v)
    back, sample = v[v <= t], v[v > t]
    lo = min(float(back.mean() + 2 * back.std()), float(t))
    views = [np.percentile(volume.max(axis=a), 99.5) for a in range(volume.ndim)]
    hi = max(float(np.percentile(sample, 99.5)), float(np.median(views)))
    return (lo, hi) if hi > lo else (0.0, float(v.max()))
