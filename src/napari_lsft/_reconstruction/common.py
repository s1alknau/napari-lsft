"""Small helpers shared by the measurements on a raw stack."""

from typing import Tuple

import numpy as np


def angles_rad(n_angles: int, angle_start: float, angle_stop: float) -> np.ndarray:
    """Acquisition angles: ``n_angles`` steps from start, stop excluded."""
    return np.linspace(np.radians(angle_start), np.radians(angle_stop),
                       n_angles, endpoint=False)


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
    close enough to read the axis from.
    """
    n = len(angles)
    if n < 2:
        return []
    step = abs(angles[1] - angles[0])
    tol = max(1.5 * step, np.radians(0.5))
    pairs = []
    for i in range(n):
        d = np.abs(((angles - angles[i] - np.pi) + np.pi) % (2 * np.pi) - np.pi)
        j = int(np.argmin(d))
        if j > i and d[j] <= tol:
            pairs.append((i, j))
    return pairs
