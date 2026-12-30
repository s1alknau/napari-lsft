"""What is put right in the raw frames: wobble and brightness."""

from typing import Dict, Optional, Tuple

import numpy as np
from scipy.ndimage import gaussian_filter1d

from .common import angles_rad, split_rows, subpixel_peak, whole_turns


def _neighbour_shifts(f: np.ndarray, max_lag: int, closed: bool):
    """Shift along y from each frame of ``f`` to the next (with ``closed``
    also from the last to the first), and how alike they are (0 to 1).

    Rows are high-pass filtered first (structure, not the broad outline,
    carries the shift), then cross-correlated along y and summed over rows;
    the peak is refined by a parabola.
    """
    lags = np.arange(-max_lag, max_lag + 1)
    n = f.shape[2]

    def prep(a):
        a = a - gaussian_filter1d(a, 5.0, axis=1)
        a = a - a.mean(axis=1, keepdims=True)
        return np.fft.rfft(a, 2 * n, axis=1), float(np.sum(a * a))

    first = previous = prep(f[0])
    shifts, alike = [], []
    for i in range(1, len(f) + int(closed)):
        this = prep(f[i]) if i < len(f) else first
        cc = np.fft.irfft((np.conj(previous[0]) * this[0]).sum(axis=0), 2 * n)[lags]
        k, height = subpixel_peak(cc)
        shifts.append(k - max_lag)
        alike.append(height / max(np.sqrt(previous[1] * this[1]), 1e-12))
        previous = this
    return np.array(shifts), np.array(alike)


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Median over the first axis, with one weight per row."""
    order = np.argsort(values, axis=0)
    w = np.cumsum(weights[order], axis=0)
    k = np.argmax(w >= 0.5 * w[-1], axis=0)
    return np.take_along_axis(values, np.take_along_axis(order, k[None], 0), 0)[0]


def estimate_wobble(
    data: np.ndarray,
    angle_start: float,
    angle_stop: float,
    max_shift: Optional[int] = None,
    n_bands: int = 11,
    scale: float = 1.0,
) -> Dict[str, object]:
    """Per-frame in-plane shift of the sample against the rotation axis.

    Neighbouring frames, one angular step apart, show almost the same plane.
    The sideways shift between them, found by cross-correlation and summed up
    frame by frame, gives each frame's displacement. Two things move there:

    * the sample against the axis - the wobble, the same in every row;
    * the outline of anything that does not lie on the axis. The plane
      turns through it, and its section swings to and fro once per turn
      (a tube at distance d: by d * cos(angle)), differently in every row
      if the sample is bent. That is its shape, not a movement.

    So the shifts are measured in bands of rows, the part that swings once
    per turn is removed from each, and the median over the bands is taken.
    A real wobble at exactly once per turn is lost with it. It cannot be told
    from a sample off the axis, and mostly acts like one: the volume is moved
    sideways, not blurred.

    Over full turns the sum must come back to zero; what is left over is
    drift of the estimate and is spread out linearly. Only the in-plane part
    can be corrected: movement across the sheet changes *which* plane is
    seen, and no shift brings that back. A scan of less than half a turn is
    too short to tell the two apart: nothing is corrected.

    ``scale``: how much smaller the frames were made; only ``info`` uses it,
    to speak of full-resolution pixels.
    """
    data = np.asarray(data, dtype=np.float32)
    n_angles, n_x, n_y = data.shape
    if max_shift is None:
        max_shift = max(3, n_y // 10)
    max_shift = min(max_shift, n_y - 1)
    span = abs(angle_stop - angle_start)
    # Whole frames may end just before half a turn.
    if span < 180.0 - max(1.0, span / n_angles) or n_angles < 8:
        return {"shifts": np.zeros(n_angles), "applied": False, "rms": 0.0,
                "info": "wobble not corrected: needs half a turn or more"}
    closed = whole_turns(angle_start, angle_stop) > 0
    theta = angles_rad(n_angles, angle_start, angle_stop)
    swing = np.stack([np.ones(n_angles), np.cos(theta), np.sin(theta)], axis=1)

    paths, weights = [], []
    for lo, hi in split_rows(n_x, n_bands):
        steps, alike = _neighbour_shifts(data[:, lo:hi], max_shift, closed)
        u = np.r_[0.0, np.cumsum(steps[:n_angles - 1])]
        if closed:
            u = u - steps.sum() * np.arange(n_angles) / n_angles
        paths.append(u - swing @ np.linalg.lstsq(swing, u, rcond=None)[0])
        weights.append(max(float(np.median(alike)), 0.0))
    # Rows without a sample show noise, which looks different in every frame.
    weights = np.array(weights)
    weights[weights < 0.5 * weights.max()] = 0.0
    u = _weighted_median(np.array(paths), weights)
    u = np.clip(u - u.mean(), -0.1 * n_y, 0.1 * n_y)
    rms = float(np.sqrt(np.mean(u ** 2)))
    return {"shifts": u, "applied": True, "rms": rms,
            "info": (f"wobble rms {rms / scale:.2f} px, "
                     f"peak {np.abs(u).max() / scale:.2f} px")}


def normalize_intensity(
    data: np.ndarray, offset: float, tilt: float, half_width: int = 3,
) -> Tuple[np.ndarray, Dict[str, object]]:
    """Even out laser drift and bleaching between frames.

    The rotation axis itself lies in every section, so the pixels along it
    show the same sample at every angle. Their brightness per frame is
    scaled to the median over all frames. Skipped when there is too little
    signal on the axis to trust (an empty capillary centre).
    """
    n_angles, n_x, n_y = data.shape
    xc = (n_x - 1) / 2.0
    vals = np.zeros(n_angles)
    rows = np.arange(n_x)
    centre = np.round(n_y / 2.0 + offset + tilt * (rows - xc)).astype(int)
    for i in range(n_angles):
        s = [data[i, x, max(0, c - half_width):min(n_y, c + half_width + 1)]
             for x, c in zip(rows, centre)]
        vals[i] = np.median(np.concatenate(s))
    ref = float(np.median(vals))
    top = float(np.percentile(data, 99))
    if ref <= 0.02 * top or np.any(vals <= 0):
        return data, {"applied": False,
                      "info": "too little signal on the axis - not normalised"}
    gain = np.clip(ref / vals, 0.5, 2.0)
    return (data * gain[:, None, None]).astype(np.float32), {
        "applied": True, "gain_range": (float(gain.min()), float(gain.max())),
        "info": f"frame gains {gain.min():.2f}..{gain.max():.2f}"}
