"""Small helpers shared by the measurements on a raw stack."""

from typing import Tuple

import numpy as np


def angles_rad(n_angles: int, angle_start: float, angle_stop: float) -> np.ndarray:
    """Acquisition angles: ``n_angles`` steps from start, stop excluded."""
    return np.linspace(np.radians(angle_start), np.radians(angle_stop),
                       n_angles, endpoint=False)


def frames_between(n_angles: int, angle_start: float, angle_stop: float,
                   first: float, last: float) -> Tuple[slice, float, float]:
    """The frames of a scan taken from ``first`` up to, not including, ``last``.

    The scan covers ``angle_start`` to ``angle_stop`` with ``n_angles`` frames.
    Angles count on over several turns: 370 is not 10 but one turn later.
    Returns the slice of the frames and the range they cover, like
    ``angle_start`` and ``angle_stop`` for the whole scan.
    """
    step = (angle_stop - angle_start) / max(n_angles, 1)
    if step == 0:
        return slice(0, 0), angle_start, angle_start
    if (last - first) * step < 0:  # the scan ran the other way
        first, last = last, first
    # An angle typed with two decimals still means the frame it was read from.
    tolerance = min(0.006 / abs(step), 0.25)
    lo, hi = (int(np.clip(np.ceil((angle - angle_start) / step - tolerance), 0, n_angles))
              for angle in (first, last))
    hi = max(lo, hi)
    return slice(lo, hi), angle_start + lo * step, angle_start + hi * step


def whole_turns(angle_start: float, angle_stop: float) -> int:
    """Number of turns if the range is made of whole ones, else 0."""
    turns = abs(angle_stop - angle_start) / 360.0
    return round(turns) if abs(turns - round(turns)) < 1 / 360 else 0


def subpixel_peak(c: np.ndarray) -> Tuple[float, float]:
    """Index and height of the maximum of ``c``, refined by a parabola."""
    k = int(np.argmax(c))
    if 0 < k < len(c) - 1:
        a, b, d = c[k - 1], c[k], c[k + 1]
        den = a - 2 * b + d
        if den < 0:
            return k + 0.5 * (a - d) / den, float(b)
    return float(k), float(c[k])


def split_rows(n_x: int, n_bands: int):
    """Split the rows into up to ``n_bands`` contiguous bands."""
    n_bands = max(1, min(int(n_bands), n_x))
    edges = np.linspace(0, n_x, n_bands + 1).round().astype(int)
    return [(edges[i], edges[i + 1]) for i in range(n_bands)
            if edges[i + 1] > edges[i]]


def opposite_pairs(angles: np.ndarray):
    """Index pairs (i, j) whose angles differ by 180 deg, within tolerance.

    A full turn gives about n/2 pairs. A half turn (0 to 180, end excluded)
    gives one: the first frame and the last, 180 deg minus one step apart --
    close enough to read the axis from. Over several turns a frame is paired
    with those half a turn before and after it.
    """
    n = len(angles)
    if n < 2:
        return []
    step = abs(angles[1] - angles[0])
    tol = max(1.5 * step, np.radians(0.5))
    pairs = []
    for i in range(n):
        ahead = np.abs(np.abs(angles[i:] - angles[i]) - np.pi)
        j = i + int(np.argmin(ahead))
        # Near the end only a worse one than before it may be left.
        behind = np.abs(np.abs(angles[:i] - angles[i]) - np.pi).min(initial=np.inf)
        if j > i and ahead[j - i] <= tol and ahead[j - i] <= behind + 0.5 * step:
            pairs.append((i, j))
    return pairs
