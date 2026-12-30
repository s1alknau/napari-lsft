"""How the colours of one scan lie on each other in the raw frames.

The capillary stands still while the lines take turns, so wobble is the same in
every colour. What differs is the lens: it can show one colour shifted, or a
little larger, than another. That error stays where it is on the camera while
the sample turns, and this tells it from a sample that simply looks different:

* *across* the capillary the rotation axis is found in every colour by itself.
  It is one and the same axis, so the difference is the lens;
* *along* it turning changes nothing. There the colours are compared directly,
  at the same angle, which works if they show some of the same structure (the
  outline, autofluorescence). Structure of one colour beside structure of the
  other swings from side to side in a turn and averages out across, and it is
  not equally far away everywhere. So the result only counts if several places
  agree on it, and with the axis.

Two colours with nothing in common can still be laid on each other if a third
one shares structure with both: :func:`measure_colour_shifts` goes over that.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.ndimage import affine_transform, gaussian_filter, gaussian_filter1d

from .axis import estimate_rotation_axis
from .common import split_rows

#: Furthest shift looked for, px.
REACH = 8
#: Largest error (px) with which a result is still used.
GOOD_ENOUGH = 0.35


@dataclass(frozen=True)
class ColourShift:
    """Where a colour lies on the camera against the first one, in pixels of
    the full-size frames; ``size`` is how much larger it is shown (0.001 = 0.1 %),
    measured from the image centre. None = could not be measured, taken as 0."""

    along: Optional[float] = 0.0
    across: Optional[float] = 0.0
    size: float = 0.0
    #: Measured over this colour (its number in the scan), not directly.
    via: Optional[int] = None

    def then(self, other: "ColourShift", via: int) -> "ColourShift":
        """This shift and, from there on, ``other``: the first colour against a
        third one, both known against the colour ``via`` in between."""
        grow = 1.0 + other.size
        return ColourShift(grow * self.along + other.along, grow * self.across + other.across,
                           (1.0 + self.size) * grow - 1.0, via)

    @property
    def nothing(self) -> bool:
        """Too little to be worth resampling the frames."""
        return (max(abs(self.along or 0), abs(self.across or 0)) < 0.03
                and abs(self.size) < 1e-5)

    def __str__(self):
        def px(v):
            return "not measurable" if v is None else f"{v:+.2f} px"
        return (f"across {px(self.across)}, along {px(self.along)}"
                + (f", size {100 * self.size:+.2f} %" if self.size else ""))


def measure_colour_shifts(stacks, angle_start, angle_stop, prepare=np.asarray) -> list:
    """Every colour of a scan against the first: directly, or else over another
    colour that is known already. ``prepare``: applied to a stack before use."""
    stacks = list(stacks)
    angles = angle_start, angle_stop
    first = prepare(stacks[0])
    shifts = [ColourShift()] + [measure_colour_shift(first, prepare(s), *angles)
                                for s in stacks[1:]]
    del first
    missing = [k for k, shift in enumerate(shifts) if shift.along is None]
    between = [j for j in range(1, len(stacks)) if j not in missing]
    while missing and between:
        j = between.pop(0)
        middle = prepare(stacks[j])
        for k in list(missing):
            rest = measure_colour_shift(middle, prepare(stacks[k]), *angles)
            if rest.along is not None:
                shifts[k] = shifts[j].then(rest, via=j)
                missing.remove(k)
                between.append(k)  # may lead on to a further one
    return shifts


def measure_colour_shift(first, other, angle_start, angle_stop) -> ColourShift:
    """Where ``other`` lies against ``first``: stacks (n_angles, n_x, n_y) of
    one scan, best without wobble."""
    axis_1, error_1 = _axis_at_centre(first, angle_start, angle_stop)
    axis_2, error_2 = _axis_at_centre(other, angle_start, angle_stop)
    across = axis_2 - axis_1 if np.hypot(error_1, error_2) < GOOD_ENOUGH else None
    if across is not None and abs(across) > REACH:
        across = None  # no lens does that: one of the two is wrong

    found = _compare_directly(first, other, angle_start, angle_stop)
    if found is None:
        return ColourShift(None, across)
    along, direct, size = found
    if size:
        # A larger image is moved by a different amount in every row of a place.
        # Taken out, what is left is small and measured well.
        rough = ColourShift(along, direct, size)
        use = _spread(len(first))
        rest = _compare_directly(np.asarray(first)[use],
                                 straighten_colour(np.asarray(other)[use], rough),
                                 angle_start, angle_stop)
        if rest is not None:
            fine = ColourShift(*rest).then(rough, via=0)
            along, direct, size = fine.along, fine.across, fine.size
    # Size works from the image centre, the axis may lie beside it.
    at_axis = direct + size * axis_1
    if across is None:
        across = direct
    elif abs(at_axis - across) > 0.75:
        return ColourShift(None, across)  # not the same structure after all
    else:
        across -= size * axis_1
    return ColourShift(along, across, size)


def straighten_colour(stack, shift: ColourShift, n_workers: int = 4) -> np.ndarray:
    """The frames as the first colour would show them, in one resampling."""
    if shift.nothing:
        return stack
    stack = np.asarray(stack)
    centre = (np.array(stack.shape[1:]) - 1) / 2.0
    grow = 1.0 + shift.size
    start = centre * (1 - grow) + [shift.along or 0.0, shift.across or 0.0]
    out = np.empty_like(stack)  # the camera's number format takes half the memory

    def one(i):
        frame = affine_transform(stack[i].astype(np.float32), [grow, grow], start,
                                 order=3, mode="nearest")
        # Cubic interpolation swings a little beyond sharp edges.
        frame = np.clip(frame, stack[i].min(), stack[i].max())
        out[i] = np.rint(frame) if out.dtype.kind in "ui" else frame
    with ThreadPoolExecutor(max_workers=max(1, n_workers)) as pool:
        list(pool.map(one, range(len(stack))))
    return out


def _axis_at_centre(stack, angle_start, angle_stop):
    """Axis position from the image centre (px), and its error."""
    found = estimate_rotation_axis(stack, angle_start, angle_stop)
    if found["pairs"] == 0 or found["warning"]:
        return found["offset"], np.inf
    n_x = stack.shape[1]
    rows, at, weight = (np.array(v) for v in zip(*found["bands"]))
    miss = np.abs(at - stack.shape[2] / 2.0 - found["offset"]
                  - found["tilt"] * (rows - (n_x - 1) / 2.0))[weight > 0]
    near = miss[miss < 1.5]
    # Noise: positions all over the place, hardly any on the line.
    if len(near) < max(4, 0.5 * len(miss)):
        return found["offset"], np.inf
    return found["offset"], float(np.sqrt(np.mean(near ** 2) / (len(near) - 2)))


def _spread(n, n_angles=72):
    """Frames evenly spread over the turn, so that what swings averages out."""
    return np.unique(np.linspace(0, n, min(n, n_angles), endpoint=False).astype(int))


def _compare_directly(first, other, angle_start, angle_stop, n_places=8):
    """``(along, across, size)`` from what both colours show, or None.

    Cross-correlation of the two images at the same angle, summed over the
    angles, in several places along the capillary.
    """
    n, n_x, n_y = first.shape
    span = abs(angle_stop - angle_start)
    if n_x < 32 or span < 180 - max(1, span / n):
        return None  # nothing averages out
    use = _spread(n)
    if len(use) < 8:
        return None
    pad = REACH + 1
    # Away from the image border, so that nothing is moved in or out there.
    places = [(lo + pad, hi + pad) for lo, hi in
              split_rows(n_x - 2 * pad, max(3, min(n_places, n_x // 16)))]
    halves = np.zeros((2, len(places), 2 * pad + 1, 2 * pad + 1))
    power_a = np.zeros((2, len(places)))
    power_b = np.zeros((2, len(places), 2 * pad + 1))
    bright = np.zeros(n_x)  # per row: a place speaks for where its structure is
    for count, i in enumerate(use):
        a, b = (_structure(stack[i]) for stack in (first, other))
        bright += (a ** 2).sum(axis=1)
        for p, (lo, hi) in enumerate(places):
            wa, wb = np.zeros((2, hi - lo + 2 * pad, n_y + 2 * pad), np.float32)
            wa[pad:-pad, pad:-pad] = a[lo:hi]
            # The other image with its surroundings: a shift moves them in.
            wb[:, pad:-pad] = b[lo - pad:hi + pad]
            cc = np.fft.irfft2(np.conj(np.fft.rfft2(wa)) * np.fft.rfft2(wb), wa.shape)
            lags = np.arange(-pad, pad + 1)
            halves[count % 2, p] += cc[np.ix_(lags, lags)]
            power_a[count % 2, p] += (wa ** 2).sum()
            # What the other image shows in this place, for every shift along.
            sums = np.cumsum(np.concatenate([[0.0], (wb ** 2).sum(axis=1, dtype=float)]))
            power_b[count % 2, p] += sums[hi - lo:] - sums[:2 * pad + 1]

    # Without the brightness of the place itself: something bright just beside
    # it would pull the maximum over.
    def compared(cc, a, b):
        return cc / np.maximum(np.sqrt(a * b), 1e-12)[:, None]

    rows, shifts, weights = [], [], []
    for p, (lo, hi) in enumerate(places):
        alike = compared(halves[:, p].sum(0), power_a[:, p].sum(), power_b[:, p].sum(0))
        parts = [_peak(compared(*half)) for half in
                 zip(halves[:, p], power_a[:, p], power_b[:, p])]
        at = _peak(alike)
        if at is None or None in parts or alike.max() < 0.05:
            continue
        # Every other angle must say the same.
        if np.abs(np.subtract(*parts)).max() > 2 * GOOD_ENOUGH:
            continue
        rows.append(np.average(np.arange(lo, hi), weights=bright[lo:hi]) - (n_x - 1) / 2.0)
        shifts.append(at)
        weights.append(alike.max())
    if len(rows) < 3:
        return None
    return _agree(np.array(rows), np.array(shifts), np.sqrt(weights), n_x)


def _agree(rows, shifts, weights, n_x):
    """One shift and size for all places, None if they do not agree."""
    slope = 0.0
    if len(rows) >= 5:  # the ends lie further off if the image is larger
        i, j = np.triu_indices(len(rows), 1)
        slope = np.median((shifts[j, 0] - shifts[i, 0]) / (rows[j] - rows[i]))
    flat = shifts - np.outer(slope * rows, [1, 0])
    good = np.abs(flat - np.median(flat, axis=0)).max(axis=1) < 1.5
    if good.sum() < max(3, 0.6 * len(rows)):
        return None
    rows, shifts, w = rows[good], shifts[good], weights[good]
    across = np.average(shifts[:, 1], weights=w)
    along, size = np.average(shifts[:, 0], weights=w), 0.0
    miss = shifts[:, 0] - along
    if len(rows) >= 5:  # enough to tell a larger image from a shifted one
        A = np.stack([np.ones(len(rows)), rows], axis=1) * w[:, None]
        (a, slope), *_ = np.linalg.lstsq(A, shifts[:, 0] * w, rcond=None)
        rest = shifts[:, 0] - a - slope * rows
        error = np.sqrt(np.sum(rest ** 2) / (len(rows) - 2)
                        / np.sum((rows - rows.mean()) ** 2))
        # Clearly there, and more than a tenth of a pixel at the edge.
        if abs(slope) > 4 * error and abs(slope) * n_x / 2 > 0.1:
            along, size, miss = a, slope, rest
    if np.sqrt(np.mean(miss ** 2) / (len(rows) - 1)) > GOOD_ENOUGH:
        return None
    return float(along), float(across), float(size)


def _structure(frame):
    """What changes along the capillary: its walls, the same in every row, say
    nothing about a shift along it."""
    frame = gaussian_filter(np.asarray(frame, np.float32), 1.0)
    return frame - gaussian_filter1d(frame, 4.0, axis=0)


def _peak(c):
    """Lags (along, across) of the maximum to a fraction of a pixel, or None
    if it lies at the border: then it is no peak."""
    i, j = np.unravel_index(int(np.argmax(c)), c.shape)
    if not (0 < i < c.shape[0] - 1 and 0 < j < c.shape[1] - 1):
        return None

    def finer(a, b, d):
        bend = a - 2 * b + d
        return 0.5 * (a - d) / bend if bend < 0 else 0.0
    mid = c.shape[0] // 2
    return (i - mid + finer(c[i - 1, j], c[i, j], c[i + 1, j]),
            j - mid + finer(c[i, j - 1], c[i, j], c[i, j + 1]))

