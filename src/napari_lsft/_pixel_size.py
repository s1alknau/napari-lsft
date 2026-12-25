"""
Measure how many pixels lie between the lines of a reference object: a stage
micrometer, a grid or any other pattern of evenly spaced lines. No Qt here.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

import numpy as np

#: Fewer periods in the image than this are not counted as a pattern.
MIN_PERIODS = 5


class Lines(NamedTuple):
    """Evenly spaced lines in an image."""

    spacing: float     # px between two lines
    direction: tuple   # unit vector (row, column) from one line to the next
    offset: float      # distance of a line from pixel (0, 0) along it, px


def _amplitude(image, f) -> complex:
    """The image's Fourier coefficient at any frequency (row, column)."""
    rows, cols = (2 * np.pi * k * np.arange(n) for k, n in zip(f, image.shape))
    turned = image @ np.stack([np.cos(cols), -np.sin(cols)], 1).astype(image.dtype)
    return np.exp(-1j * rows) @ (turned[:, 0] + 1j * turned[:, 1])


def _without_background(image):
    """Uneven light taken off; calculated on a coarser image, as it is smooth."""
    from scipy.ndimage import gaussian_filter, map_coordinates
    n = max(1, min(image.shape) // 128)
    h, w = (size // n * n for size in image.shape)
    small = image[:h, :w].reshape(h // n, n, w // n, n).mean((1, 3))
    small = gaussian_filter(small, min(small.shape) / 6)
    rows, cols = ((np.arange(size) - (n - 1) / 2) / n for size in image.shape)
    # Rows first, then columns: much faster than every pixel at once.
    out = map_coordinates(small, np.meshgrid(rows, np.arange(small.shape[1]), indexing="ij"),
                          order=1, mode="nearest")
    lo = np.clip(np.floor(cols).astype(int), 0, max(small.shape[1] - 2, 0))
    part = np.clip(cols - lo, 0, 1).astype(image.dtype)
    hi = np.minimum(lo + 1, small.shape[1] - 1)
    return image - (out[:, lo] * (1 - part) + out[:, hi] * part).astype(image.dtype)


def _fold(flat, along, frequency):
    """How the brightness runs within one period, and which share of the
    changes along the image repeats with it (0..1)."""
    where = (along - np.floor(along.min())).astype(np.intp).ravel()
    count = np.bincount(where)
    line = np.bincount(where, flat.ravel()) / np.maximum(count, 1)
    full = count > 0.3 * count.max()  # not the corners of a tilted image
    at = (np.bincount(where, along.ravel()) / np.maximum(count, 1))[full]
    line = line[full] - line[full].mean()
    n = int(np.clip(2 / frequency, 6, 40))
    bins = np.minimum((at * frequency % 1.0 * n).astype(int), n - 1)
    profile = np.bincount(bins, line, n) / np.maximum(np.bincount(bins, minlength=n), 1)
    return profile, float((profile[bins] ** 2).sum() / max((line ** 2).sum(), 1e-30))


def find_lines(image: np.ndarray) -> Optional[Lines]:
    """The clearest pattern of evenly spaced lines, or None if there is none.

    The lines may be tilted; of a grid, one of the two directions is found.
    Longer strokes at every fifth or tenth line do not matter.
    """
    image = np.asarray(image, dtype=np.float32)
    if image.ndim != 2 or min(image.shape) < 16:
        return None
    flat = _without_background(image)
    h, w = image.shape
    shaped = (flat * np.hanning(h)[:, None] * np.hanning(w)).astype(np.float32)
    power = np.abs(np.fft.rfft2(shaped)) ** 2
    fy, fx = np.fft.fftfreq(h), np.fft.rfftfreq(w)
    noise = np.median(power)
    power[np.hypot(fy[:, None] * h, fx * w) < MIN_PERIODS] = 0
    # The strongest frequency may belong to something else, such as the outline
    # of a scale: try the next ones too.
    for _ in range(10):
        i, j = np.unravel_index(np.argmax(power), power.shape)
        if power[i, j] <= 60 * noise:
            return None
        lines = _lines_at(flat, shaped, np.array([fy[i], fx[j]]))
        if lines is not None:
            return lines
        rows = np.arange(i - 2, i + 3) % h
        power[rows[:, None], np.arange(max(j - 2, 0), min(j + 3, power.shape[1]))] = 0
    return None


def _lines_at(flat, shaped, start) -> Optional[Lines]:
    """The lines with about the frequency ``start``, if they are lines."""
    from scipy.optimize import minimize
    h, w = flat.shape
    scale = np.array([1 / h, 1 / w])

    def refine(start):  # between the grid points of the transform
        near = abs(_amplitude(shaped, start))
        best = minimize(lambda d: -abs(_amplitude(shaped, start + d * scale)), (0.0, 0.0),
                        method="Nelder-Mead", options=dict(
                            initial_simplex=[(0, 0), (0.4, 0), (0, 0.4)],
                            xatol=1e-3, fatol=1e-5 * near))
        return start + best.x * scale, -best.fun

    def share(f):
        frequency = float(np.hypot(*f))
        d = f / frequency
        along = np.arange(h)[:, None] * d[0] + np.arange(w) * d[1]
        return _fold(flat, along, frequency)

    # A quick look before the exact search.
    if share(start)[1] < 0.15:
        return None
    f, strength = refine(start)
    # Thin lines have harmonics about as strong as the spacing itself; the
    # weak pattern of longer strokes at every fifth line is not meant.
    for part in (4, 3, 2):
        if (np.hypot(*(f / part / scale)) >= MIN_PERIODS
                and abs(_amplitude(shaped, f / part)) > 0.5 * strength):
            f, strength = refine(f / part)
            break
    if np.hypot(*(f / scale)) < MIN_PERIODS:
        return None
    if f[np.argmax(np.abs(f))] < 0:
        f = -f
    profile, repeats = share(f)
    if repeats < 0.65:  # cells and beads stay below, lines are above
        return None
    # Where within a period the lines are, bright or dark.
    spread = profile - np.median(profile)
    sign = 1 if spread.max() > -spread.min() else -1
    weight = np.clip(sign * spread - 0.5 * np.abs(spread).max(), 0, None)
    n = len(profile)
    centre = np.angle((weight * np.exp(2j * np.pi * (np.arange(n) + 0.5) / n)).sum())
    frequency = float(np.hypot(*f))
    return Lines(1 / frequency, (float(f[0] / frequency), float(f[1] / frequency)),
                 float(centre / (2 * np.pi) % 1.0 / frequency))


def draw_lines(lines: Lines, shape, most: int = 300) -> list:
    """The found lines as end points ``[[row, column], [row, column]]`` within
    an image, to lay them over it."""
    d = np.array(lines.direction)
    across = np.array([-d[1], d[0]])
    corners = np.array([(0, 0), (0, shape[1] - 1), (shape[0] - 1, 0),
                        (shape[0] - 1, shape[1] - 1)], dtype=float)
    reach = corners @ d
    first = int(np.ceil((reach.min() - lines.offset) / lines.spacing))
    last = int(np.floor((reach.max() - lines.offset) / lines.spacing))
    out = []
    for n in range(first, last + 1)[:most]:
        point = d * (lines.offset + n * lines.spacing)
        lo, hi = -np.inf, np.inf  # clipped to the image
        for axis in (0, 1):
            if abs(across[axis]) > 1e-9:
                ends = sorted(((0 - point[axis]) / across[axis],
                               (shape[axis] - 1 - point[axis]) / across[axis]))
                lo, hi = max(lo, ends[0]), min(hi, ends[1])
        if hi - lo > 1:
            out.append(np.array([point + lo * across, point + hi * across]))
    return out
