"""Where the rotation axis lies on the detector: position and tilt."""

from typing import Dict

import numpy as np
from scipy.ndimage import gaussian_filter1d

from .common import angles_rad, opposite_pairs, split_rows, subpixel_peak


def _refine_mirror_axis(prof: np.ndarray, pairs, coarse: float,
                        span: float = 3.0, step: float = 0.1,
                        max_pairs: int = 60) -> float:
    """Axis position a minimising the mismatch between each profile and its
    opposite partner mirrored about a, searched around ``coarse``."""
    n_y = prof.shape[1]
    y = np.arange(n_y, dtype=np.float64)
    use = pairs if len(pairs) <= max_pairs else \
        [pairs[k] for k in np.linspace(0, len(pairs) - 1, max_pairs).astype(int)]
    cands = np.arange(coarse - span, coarse + span + 1e-9, step)
    err = np.zeros(len(cands))
    for n, a in enumerate(cands):
        src = 2 * a - y
        ok = (src >= 0) & (src <= n_y - 1)
        if ok.sum() < n_y // 4:
            err[n] = np.inf
            continue
        e = 0.0
        for i, j in use:
            m = np.interp(src[ok], y, prof[j])
            e += np.mean((prof[i][ok] - m) ** 2)
        err[n] = e
    k = int(np.argmin(err))
    if 0 < k < len(cands) - 1 and np.isfinite(err[k - 1:k + 2]).all():
        a_, b_, d_ = err[k - 1], err[k], err[k + 1]
        den = a_ - 2 * b_ + d_
        if den > 0:
            return float(cands[k] + 0.5 * step * (a_ - d_) / den)
    return float(cands[k])


def _on_common_line(rows: np.ndarray, pos: np.ndarray, w: np.ndarray,
                    tol: float = 1.5, max_tilt: float = 0.2) -> np.ndarray:
    """Which bands lie on the line that most of the weight agrees on.

    Rows without a sample give an axis position too, but a random one, and
    noise can match its mirror image well by chance. The axis is one straight
    line, so the bands that see it agree; the others do not count.
    """
    best, score = np.ones(len(rows), bool), -1.0
    for i in range(len(rows)):
        for j in range(i, len(rows)):  # i == j: a line without tilt
            if not (w[i] > 0 and w[j] > 0):
                continue
            tilt = (pos[j] - pos[i]) / (rows[j] - rows[i]) if j > i else 0.0
            if abs(tilt) > max_tilt:
                continue
            miss = np.abs(pos - pos[i] - tilt * (rows - rows[i]))
            # Close bands count more, so equal supporters are told apart.
            total = float(np.sum(w * np.clip(1.0 - (miss / tol) ** 2, 0.0, None)))
            if total > score:
                best, score = miss <= tol, total
    return best


def estimate_rotation_axis(
    data: np.ndarray,
    angle_start: float = 0.0,
    angle_stop: float = 360.0,
    n_bands: int = 16,
    flatten_px: float = 3.0,
) -> Dict[str, object]:
    """Find where the rotation axis lies on the detector, row by row.

    Two frames 180 deg apart show the same plane of the sample, mirrored
    about the axis. Within a band of rows, the mirrored profile of one frame
    is cross-correlated with the profile of the other; the shift that matches
    them gives the axis position, to a fraction of a pixel. All opposite pairs
    are summed, so noise and any wobble average out. Doing it in bands along
    the axis gives a position per band, and a straight line through them gives
    the axis offset and its tilt against the pixel columns. Bands off the line
    that most agree on (rows without a sample) are left out.

    In tissue that absorbs or scatters, opposite frames are *not* mirror
    images in brightness: the sheet comes in from the same side of the
    detector in both, so one frame shows the plane bright on the left, the
    other bright on the right. Each profile is therefore divided by its own
    smooth envelope (Gaussian, ``flatten_px``) first, so the structure is
    matched and the slow brightness change is not (0 = off).

    Returns a dict: ``offset`` (axis position minus ``n_y / 2``, pixels, at
    the centre row), ``tilt`` (pixels per row), ``pairs`` (opposite pairs
    used), ``bands`` (list of (row, position, weight)), ``method`` and
    ``warning`` (empty unless the result is doubtful).
    """
    data = np.asarray(data, dtype=np.float32)
    n_angles, n_x, n_y = data.shape
    angles = angles_rad(n_angles, angle_start, angle_stop)
    pairs = opposite_pairs(angles)
    xc = (n_x - 1) / 2.0
    if not pairs:
        return {"offset": 0.0, "tilt": 0.0, "pairs": 0, "bands": [],
                "warning": "", "method": "none: no frames 180 deg apart"}

    results, signals = [], []
    paired = sorted({k for pair in pairs for k in pair})
    for lo, hi in split_rows(n_x, n_bands):
        prof = data[:, lo:hi, :].mean(axis=1)            # (n_angles, n_y)
        signals.append(float(prof[paired].std(axis=1).mean()))
        if flatten_px > 0:
            env = gaussian_filter1d(prof, flatten_px, axis=1, mode="constant")
            prof = prof / (env + 0.1 * max(float(prof.max()), 1e-12))
        corr = np.zeros(2 * n_y - 1)
        for i, j in pairs:
            a = prof[i] - prof[i].mean()
            r = prof[j][::-1] - prof[j].mean()
            na, nr = np.linalg.norm(a), np.linalg.norm(r)
            if na == 0 or nr == 0:
                continue
            # corr[lag + n_y - 1] = sum_y a(y) * r(y + lag)
            corr += np.correlate(r, a, mode="full") / (na * nr)
        corr /= len(pairs)
        # Only lags that keep the axis in the middle half of the detector.
        lags = np.arange(-(n_y - 1), n_y)
        allowed = np.abs(lags) <= n_y // 2
        c = np.where(allowed, corr, -np.inf)
        k, height = subpixel_peak(np.nan_to_num(c, neginf=-1e9))
        s = k - (n_y - 1)                    # profile_i(y) = mirrored_j(y + s)
        coarse = (n_y - 1 - s) / 2.0
        # The correlation peak is biased towards zero lag for broad profiles
        # (more overlap there), so refine by matching directly: the axis is
        # where profile_i(y) == profile_j(2a - y) best, over the overlap.
        axis = _refine_mirror_axis(prof, pairs, coarse)
        results.append(((lo + hi - 1) / 2.0, axis, max(height, 0.0)))

    rows = np.array([r[0] for r in results])
    pos = np.array([r[1] for r in results])
    w = np.array([r[2] for r in results])
    good = w >= 0.3 * w.max() if w.max() > 0 else np.zeros_like(w, bool)
    n_seen = int(good.sum())
    # Dim rows have less of a say in where the line is, noise the least.
    w = w * good * np.sqrt(np.array(signals) / max(max(signals), 1e-12))
    good &= _on_common_line(rows, pos, w)
    if good.sum() >= 3:
        A = np.vstack([np.ones(good.sum()), rows[good] - xc]).T
        W = np.sqrt(w[good])
        coef, *_ = np.linalg.lstsq(A * W[:, None], pos[good] * W, rcond=None)
        a0, tilt = float(coef[0]), float(coef[1])
        method = f"{len(pairs)} opposite pair(s), {int(good.sum())} of {n_seen} bands, line fit"
    elif good.any():
        a0, tilt = float(np.average(pos[good], weights=w[good])), 0.0
        method = f"{len(pairs)} opposite pair(s), too few bands for a tilt"
    else:
        a0, tilt = n_y / 2.0, 0.0
        method = "none: no correlation between opposite frames"
    # That many bands of plain noise fall on one line by chance.
    warning = ("" if good.sum() > 4 or n_x < 5 else
               "axis uncertain, too little structure: check it"
               + (" or scan 360 deg" if len(pairs) < 2 else ""))
    return {"offset": a0 - n_y / 2.0, "tilt": tilt, "pairs": len(pairs),
            "warning": warning,
            "bands": list(zip(rows.tolist(), pos.tolist(), w.tolist())),
            "method": method}
