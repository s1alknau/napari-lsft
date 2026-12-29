"""Finding the capillary in a reconstructed volume, and removing it.

In every slice the inner edge of the wall is a circle, all along the capillary
the same one, only shifted a little if the capillary is tilted. It shows as an
edge that nearly all directions see at the same distance from its centre. The
sample can have round edges too, so the outermost such circle counts.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.ndimage import gaussian_filter, gaussian_filter1d, map_coordinates

N_RAYS = 120
SEE_IT = 0.75     # share of the directions that must see the edge
STEP = 0.5        # sampling along a ray, px


@dataclass(frozen=True)
class Capillary:
    """The inner edge of the wall, in voxels of the volume."""

    radius: float
    centre: tuple            # (y, z) in the middle slice
    tilt: tuple = (0.0, 0.0)  # shift of the centre per slice

    def centres(self, n_x: int) -> np.ndarray:
        """Centre (y, z) in every slice."""
        x = np.arange(n_x)[:, None] - (n_x - 1) / 2.0
        return np.asarray(self.centre)[None] + x * np.asarray(self.tilt)[None]


def _rays(image, centre, r):
    """Brightness along the rays from ``centre``: (rays, r); NaN outside."""
    a = np.linspace(0, 2 * np.pi, N_RAYS, endpoint=False)[:, None]
    at = np.stack([centre[0] + r * np.cos(a), centre[1] + r * np.sin(a)])
    return map_coordinates(image, at, order=1, mode="constant", cval=np.nan)


def _agreed(steps):
    """Per radius, the brightness step that ``SEE_IT`` of the rays reach at
    least, all in the same direction; 0 where they disagree."""
    low, high = np.quantile(steps, (1 - SEE_IT, SEE_IT), axis=0)
    return np.maximum(np.maximum(low, -high), 0)


def _slope(image, centre, r):
    return np.gradient(np.nan_to_num(_rays(image, centre, r)), STEP, axis=1)


def _prepare(slices):
    """Mean of some slices, without what the detector did not cover, and the
    largest radius around the middle to look at."""
    image = slices.mean(0)
    n = image.shape[0]
    at = np.arange(n) - (n - 1) / 2.0
    r = np.hypot(at[:, None], at[None, :])
    filled = r[image != 0]
    # The end of the covered circle is an edge as well, but not the capillary.
    reach = min(float(filled.max()) if filled.size else 0.0, n / 2.0) - 3.0
    return gaussian_filter(image, 1.0), reach


def _search(image, reach):
    """Centre and radius of the outermost circle, to about 1 px."""
    mid = (image.shape[0] - 1) / 2.0
    noise = 1.48 * np.median(np.abs(np.gradient(image, axis=0)))
    least = max(2 * noise, 0.004 * float(np.quantile(image, 0.999)))

    def best(centres):
        """Per centre the outermost agreed edge: (radius, strength, centre)."""
        found = []
        for c in centres:
            off = np.hypot(c[0] - mid, c[1] - mid)
            r = np.arange(5.0, reach - off, STEP)
            if len(r) < 10:
                continue
            strength = _agreed(_slope(image, c, r))
            hits = np.nonzero(strength > least)[0]
            if len(hits):
                # Strongest within the outermost edge.
                near = hits[r[hits] > 0.93 * r[hits[-1]]]
                i = near[strength[near].argmax()]
                found.append((r[i], strength[i], c))
        if not found:
            return None
        outer = max(f[0] for f in found)
        return max((f for f in found if f[0] > 0.85 * outer), key=lambda f: f[1])

    step = max(2.0, image.shape[0] / 60.0)
    shifts = np.arange(-6, 7) * step
    found = best([(mid + a, mid + b) for a in shifts for b in shifts])
    while found is not None and step > 0.5:
        step /= 2
        c = found[2]
        found = best([(c[0] + a * step, c[1] + b * step)
                      for a in (-2, -1, 0, 1, 2) for b in (-2, -1, 0, 1, 2)])
    return found


def _centre_of(image, centre, radius):
    """The centre in one part of the capillary, from where each ray crosses
    the edge near ``radius``; None if too few do."""
    r = np.arange(max(2.0, 0.85 * radius), 1.15 * radius, STEP)
    slope = _slope(image, centre, r)
    sign = np.sign(np.median(slope[:, np.abs(r - radius) < 1.5]))
    at = r[(slope * sign).argmax(1)]
    a = np.linspace(0, 2 * np.pi, N_RAYS, endpoint=False)
    keep = np.abs(at - np.median(at)) < 4
    # at = R + dy cos(a) + dz sin(a)
    system = np.stack([np.ones(N_RAYS), np.cos(a), np.sin(a)], 1)
    for _ in range(4):
        if keep.sum() < 0.5 * N_RAYS:
            return None
        fit, *_rest = np.linalg.lstsq(system[keep], at[keep], rcond=None)
        off = np.abs(at - system @ fit)
        keep = off < max(1.0, 2.5 * np.median(off[keep]))
    return centre[0] + fit[1], centre[1] + fit[2]


def find_capillary(volume: np.ndarray) -> Optional[Capillary]:
    """The inner edge of the capillary's wall, or None if there is none to see."""
    n_x = volume.shape[0]
    image, reach = _prepare(volume)
    found = _search(image, reach)
    if found is None:
        return None
    radius, _strength, centre = found

    # Tilt: the centre in parts of the capillary, and a line through them.
    parts = np.array_split(np.arange(n_x), min(8, max(1, n_x // 4)))
    x, centres = [], []
    for part in parts:
        c = _centre_of(_prepare(volume[part[0]:part[-1] + 1])[0], centre, radius)
        if c is not None:
            x.append(part.mean() - (n_x - 1) / 2.0)
            centres.append(c)
    tilt = (0.0, 0.0)
    if len(x) >= 3:
        x, centres = np.array(x), np.array(centres)
        pairs = [(i, j) for i in range(len(x)) for j in range(i)]
        tilt = np.median([(centres[i] - centres[j]) / (x[i] - x[j]) for i, j in pairs], 0)
        centre = np.median(centres - x[:, None] * tilt, 0)

    # Where the wall begins: inwards from the edge until the brightness is even.
    shape = Capillary(radius, tuple(map(float, centre)), tuple(map(float, tilt)))
    r = np.arange(2.0, 1.1 * radius, STEP)
    picks = np.unique(np.linspace(0, n_x - 1, min(n_x, 60)).astype(int))
    at = shape.centres(n_x)
    lines = np.mean([np.nan_to_num(_rays(volume[i], at[i], r)) for i in picks], 0)
    slope = np.gradient(gaussian_filter1d(np.median(lines, 0), 1.0), STEP)
    i = int(np.argmin(np.abs(r - radius)))
    rise = [k for k in range(int(0.8 * i), i + 1) if slope[k] > 0.3 * np.abs(slope[i])]
    if slope[i] < 0 and rise:   # found the outside of a bright wall
        i = rise[int(np.argmax(slope[rise]))]
    top = abs(slope[i])
    while i > 0 and abs(slope[i]) > 0.1 * top and slope[i] * slope[i - 1] > 0:
        i -= 1
    return Capillary(float(r[i]), shape.centre, shape.tilt)


def brightest_in_view(volume: np.ndarray) -> float:
    """The brightest 0.5 % of what the 3D view shows: the brightest voxel along
    each line of sight. Beads count here; among all voxels they are too few."""
    return float(np.median([np.percentile(volume.max(axis=a), 99.5)
                            for a in range(volume.ndim)]))


def cuts_the_sample(volume: np.ndarray, capillary: Capillary) -> bool:
    """Whether many bright parts would go too: then the circle is probably an edge
    of the sample, and the capillary itself cannot be seen."""
    seen = volume[::max(1, len(volume) // 60)]
    # The wall alone must not set what is bright, or it is taken for the sample.
    bright = 0.5 * max(float(np.quantile(seen, 0.999)), brightest_in_view(volume))
    left = np.count_nonzero(remove_capillary(volume, capillary) > bright)
    return left < 0.8 * np.count_nonzero(volume > bright)


def remove_capillary(volume: np.ndarray, capillary: Capillary) -> np.ndarray:
    """A copy with nothing from the inner edge of the wall outwards."""
    out = np.array(volume)
    y, z = (np.arange(n, dtype=np.float32) for n in volume.shape[1:])
    for piece, (cy, cz) in zip(out, capillary.centres(len(out))):
        piece[(y[:, None] - cy) ** 2 + (z[None, :] - cz) ** 2 > capillary.radius ** 2] = 0
    return out
