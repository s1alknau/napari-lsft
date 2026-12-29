"""
Measure how many pixels lie between the lines of a reference object: a stage
micrometer, a grid or any other pattern of evenly spaced lines. No Qt here.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

import numpy as np

#: Fewer periods in the image than this are not counted as a pattern.
MIN_PERIODS = 5
#: In a part of the image it takes more: a few even blobs are soon found
#: somewhere.
MIN_PERIODS_PART = 10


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


def _fold(flat, along, frequency, mask=None):
    """How the brightness runs within one period, and which share of the
    changes along the image (or its part ``mask``) repeats with it (0..1)."""
    if mask is not None:
        flat, along = flat[mask], along[mask]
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


def _steady(flat, f, mask) -> bool:
    """Is there a line in every period of a part of the image, and always at
    the same place in it? A single edge can look like a pattern otherwise."""
    rows, cols = np.nonzero(mask)
    phase = rows * f[0] + cols * f[1]
    period = np.floor(phase).astype(np.intp)
    period -= period.min()
    count = np.bincount(period)
    values, turn = flat[mask], 2 * np.pi * phase
    waves = (np.bincount(period, values * np.cos(turn))
             + 1j * np.bincount(period, values * np.sin(turn))) / np.maximum(count, 1)
    waves = waves[count > 0.3 * count.max()]
    if len(waves) < MIN_PERIODS_PART:
        return False
    # 1 if all are the same; real lines reach 0.98, chance about 0.8.
    alike = abs(waves.sum()) / np.sqrt(len(waves) * (np.abs(waves) ** 2).sum())
    return alike > 0.95


def find_lines(image: np.ndarray) -> Optional[Lines]:
    """The clearest pattern of evenly spaced lines, or None if there is none.

    The lines may be tilted; of a grid, one of the two directions is found.
    Longer strokes at every fifth or tenth line do not matter, and the lines
    may fill a part of the image only, as those of a stage micrometer do.
    """
    image = np.asarray(image, dtype=np.float32)
    if image.ndim != 2 or min(image.shape) < 16:
        return None
    flat = _without_background(image)
    return _lines_everywhere(flat) or _lines_in_a_part(flat)


def _lines_everywhere(flat) -> Optional[Lines]:
    """Lines that fill most of the image."""
    h, w = flat.shape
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


def _local_frequencies(flat, most: int = 6) -> list:
    """The clearest frequencies of small tiles of the image, best first."""
    from scipy.fft import rfft2
    found = []
    for size in (128, 256, 512, 1024):  # small ones for short, close strokes
        if size > min(flat.shape):
            break
        window = np.outer(np.hanning(size), np.hanning(size)).astype(np.float32)
        f = np.fft.fftfreq(size), np.fft.rfftfreq(size)
        slow = np.hypot(f[0][:, None], f[1]) * size < MIN_PERIODS
        starts = [np.linspace(0, n - size, int(np.ceil(2 * n / size)) - 1).astype(int)
                  for n in flat.shape]
        for top in starts[0]:
            tiles = np.stack([flat[top:top + size, left:left + size] for left in starts[1]])
            tiles = (tiles - tiles.mean((1, 2), keepdims=True)) * window
            for power in np.abs(rfft2(tiles, workers=4)) ** 2:
                power[slow] = 0
                i, j = np.unravel_index(np.argmax(power), power.shape)
                if power[i, j] > 60 * np.median(power[::3, ::3]):
                    # Strong and clear at once: faint noise can be even too.
                    found.append((power[i, j] ** 2 / size ** 4 / power.sum(),
                                  f[0][i], f[1][j], size))
    found.sort(reverse=True)
    chosen = []
    for _score, fy, fx, size in found:
        if all(min(np.hypot(fy - a, fx - b), np.hypot(fy + a, fx + b)) > 2 / min(size, n)
               for a, b, n in chosen):
            chosen.append((fy, fx, size))
        if len(chosen) == most:
            break
    return chosen


def _smooth(image, sigma):
    """About a Gaussian filter, but as fast for a large ``sigma``."""
    from scipy.ndimage import uniform_filter
    size = max(1, round(sigma * 6 ** 0.5))
    return uniform_filter(uniform_filter(image, size, mode="constant"), size, mode="constant")


def _lines_in_a_part(flat) -> Optional[Lines]:
    """Lines that fill only a part of the image: find where they are, then
    measure there."""
    from scipy.ndimage import find_objects, gaussian_filter, label
    h, w = flat.shape
    for fy, fx, size in _local_frequencies(flat):
        spacing = 1 / np.hypot(fy, fx)
        # How strong the pattern is around every point, on a coarser image.
        n = max(1, int(spacing / 2))
        rows, cols = h // n, w // n
        turned = (flat * np.exp(-2j * np.pi * fy * np.arange(h))[:, None].astype(np.complex64)
                  * np.exp(-2j * np.pi * fx * np.arange(w)).astype(np.complex64))
        turned = turned[:rows * n, :cols * n].reshape(rows, n, cols, n).mean((1, 3))
        sigma = 1.2 * spacing / n
        strength = np.abs(gaussian_filter(turned.real, sigma)
                          + 1j * gaussian_filter(turned.imag, sigma))
        parts, count = label(strength > 0.5 * np.percentile(strength, 99.5))
        if not count:
            continue
        largest = np.argmax(np.bincount(parts.ravel())[1:]) + 1
        box = find_objects(parts)[largest - 1]
        mask = np.repeat(np.repeat(parts[box] == largest, n, 0), n, 1)
        top, left = box[0].start * n, box[1].start * n
        part = flat[top:top + mask.shape[0], left:left + mask.shape[1]]
        if min(part.shape) < 8:
            continue
        # The brightness between the lines may still change slowly here.
        inside = mask.astype(np.float32)
        soft = _smooth(inside, spacing / 2)
        part = (part - _smooth(part * inside, 2 * spacing)
                / np.maximum(_smooth(inside, 2 * spacing), 1e-3)) * inside
        shaped = (part * soft).astype(np.float32)
        # A tile knows the frequency only roughly: the clearest one near it.
        shape = [int(2 ** np.ceil(np.log2(2 * k))) for k in shaped.shape]
        power = np.abs(np.fft.rfft2(shaped, shape))
        ways = np.fft.fftfreq(shape[0])[:, None], np.fft.rfftfreq(shape[1])
        near = np.minimum(np.hypot(ways[0] - fy, ways[1] - fx),
                          np.hypot(ways[0] + fy, ways[1] + fx)) < 1.5 / size
        i, j = np.unravel_index(np.argmax(power * near), power.shape)
        lines = _lines_at(part, shaped, np.array([ways[0][i, 0], ways[1][j]]), mask)
        if lines is not None:
            shift = top * lines.direction[0] + left * lines.direction[1]
            return lines._replace(offset=float((lines.offset + shift) % lines.spacing))
    return None


def _lines_at(flat, shaped, start, mask=None) -> Optional[Lines]:
    """The lines with about the frequency ``start``, if they are lines;
    with ``mask``, only this part of the image counts."""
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
        return _fold(flat, along, frequency, mask)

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
    if mask is not None and not _steady(flat, f, mask):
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
