"""
A test scene to drive around in: :class:`SceneRig` is a simulated camera that
looks at a 5 x 5 mm world through a 0.96 mm field of view.

The position of a :class:`~napari_lsft._devices.stage.SimulatedStage` is the point of
the scene in the image centre: X + looks further right, Y + further up. Every
object is sharp at its own height Z, so each needs focusing.

A capillary stands upright at X = 0 with three samples in it. It turns with
the rotation axis and shows light-sheet sections, so it can be scanned and
reconstructed. The targets beside it are flat and do not turn. Crosses every
500 um carry their coordinates, to compare with the position readout.

The laser lines show different parts of what is in the capillary, for scans in
several colours: 488 nm all of it, 532 and 632 nm the polyp's tentacles and one
bright spot, the larva's inner layer and half of the beads, 405 nm the rest.
"""

from __future__ import annotations

import numpy as np

from .simulate import SimulatedRig

PX_UM = 4.0        # one camera pixel in the scene
FIELD_PX = 240     # square image
HALF_UM = 2500.0   # the flat targets reach from -HALF_UM to +HALF_UM
R_CAP = 300.0      # capillary radius
Z_CAP = 30.0       # height of its axis, where the light sheet is
SHEET_UM = 6.0     # half-thickness of the sheet (sigma)

#: Where to drive: name -> stage position. Without Z: focusing is the exercise.
LANDMARKS = {
    "Polyp": {"X": 0.0, "Y": 0.0},
    "Larva": {"X": 0.0, "Y": 1400.0},
    "Beads in the capillary": {"X": 0.0, "Y": -1400.0},
    "Grid 100 µm": {"X": -1400.0, "Y": 1400.0},
    "Star target": {"X": 1400.0, "Y": 1400.0},
    "Beads at three heights": {"X": -1400.0, "Y": -1400.0},
    "Line widths": {"X": 1400.0, "Y": -1400.0},
}


def _flat_targets(rng) -> dict:
    """The flat part of the scene: ``{height Z: image}``, row 0 at the top."""
    from PIL import Image, ImageDraw, ImageFont

    n = int(2 * HALF_UM / PX_UM)
    font = ImageFont.load_default()
    axis = (np.arange(n) + 0.5) * PX_UM - HALF_UM
    layers = {}

    def px(x, y):
        return (x + HALF_UM) / PX_UM, (HALF_UM - y) / PX_UM

    def add(z, img):
        layers[z] = layers.get(z, 0) + np.asarray(img, dtype=np.float32)

    def canvas():
        img = Image.new("L", (n, n))
        return img, ImageDraw.Draw(img)

    # Crosses with coordinates, except where the capillary is. The arms are
    # short enough to stay out of a scan's image, which ends 20 um before the
    # crosses at +-500: one standing column there becomes a ring in the volume.
    img, draw = canvas()
    for x in range(-2000, 2001, 500):
        for y in range(-2000, 2001, 500):
            if x == 0:
                continue
            u, v = px(x, y)
            draw.line((u - 3, v, u + 3, v), fill=70)
            draw.line((u, v - 3, u, v + 3), fill=70)
            # Text on the side away from the capillary: what stands still
            # in the image of a scan makes streaks in the volume.
            text = f"{x}, {y}"
            left = u - 5 - draw.textlength(text, font=font) if x == -500 else u + 5
            draw.text((left, v + 4), text, fill=70, font=font)
    add(Z_CAP, img)

    # Grid, 100 um spacing, with a thick frame.
    img, draw = canvas()
    for i in range(-4, 5):
        w = 3 if abs(i) == 4 else 1
        draw.line((*px(-1400 + 100 * i, 1000), *px(-1400 + 100 * i, 1800)), 170, w)
        draw.line((*px(-1800, 1400 + 100 * i), *px(-1000, 1400 + 100 * i)), 170, w)
    add(10.0, img)

    # Star with 24 rays.
    x, y = axis[None, :] - 1400, -axis[:, None] - 1400
    r = np.hypot(x, y)
    ray = np.clip(0.5 + 4 * np.sin(24 * np.arctan2(y, x)) * r / 400, 0, 1)
    add(40.0, 180 * ray * (r < 400))

    # Beads, each at one of three heights.
    for z in (-20.0, 20.0, 60.0):
        img = np.zeros((n, n), dtype=np.float32)
        for _ in range(14):
            bx, by = rng.uniform(-380, 380, 2) + (-1400, -1400)
            s2 = 2 * rng.uniform(7, 12) ** 2
            img += rng.uniform(140, 230) * np.outer(np.exp(-(-axis - by) ** 2 / s2),
                                                    np.exp(-(axis - bx) ** 2 / s2))
        add(z, img)

    # Groups of three bars, labelled with their width.
    img, draw = canvas()
    for w, x, y in ((80, 1040, -1050), (40, 1500, -1050), (20, 1040, -1500),
                    (12, 1260, -1500), (8, 1500, -1500)):
        for k in range(3):
            left, top = px(x + 2 * k * w, y)
            draw.rectangle((left, top, left + w / PX_UM - 1, top + 74), fill=180)
        draw.text((px(x, y)[0], px(x, y)[1] - 14), f"{w} um", fill=140, font=font)
    add(0.0, img)
    return {z: img / 255.0 for z, img in layers.items()}


#: Laser channel -> what it makes glow: 1 = all, 2 = the "red" parts, 3 = the rest.
ALL, RED, REST = 1, 2, 3
GLOWS = {1: ALL, 2: RED, 3: RED, 4: REST}


def _polyp(y, u, v, part=ALL):
    """A sea-anemone polyp, 0.7 mm long: a hollow body with folds inside and
    eight tentacles."""
    u, v = u - 30 * np.sin(y / 200.0), v - 20
    r, phi = np.hypot(u, v), np.arctan2(v, u)
    inside = 1 / (1 + np.exp((np.abs(y + 110) - 230) / 8))
    wall = np.exp(-((r - 90) / 13) ** 2)
    folds = 0.5 * np.cos(4 * phi) ** 16 * (r > 25) * (r < 90)
    out = inside * np.maximum(wall, folds)
    foot = np.sqrt(r ** 2 + (y + 330) ** 2)
    out = np.maximum(out, np.exp(-(foot / 60) ** 2))
    reach = y - 110  # along the tentacles
    along = (reach > 0) * (reach < 230)
    if part == REST:
        return out
    if part == RED:
        out = np.zeros_like(out)
    for k in range(8):
        a, d = k * np.pi / 4 + 0.2, 75 + 0.45 * reach
        d2 = (u - d * np.cos(a)) ** 2 + (v - d * np.sin(a)) ** 2
        out = np.maximum(out, along * np.exp(-d2 / 16 ** 2))
    # One bright spot off the axis: a mirrored result would show.
    return out + 0.6 * np.exp(-((y + 100) ** 2 + (u - 50) ** 2 + v ** 2) / 20 ** 2)


def _larva(y, u, v, part=ALL):
    """An egg-shaped larva with two cell layers, off the axis."""
    y = y - 1400
    u = u - 70
    s = np.sqrt((y / 230) ** 2 + (u / 120) ** 2 + (v / 120) ** 2)
    cells = 0.75 + 0.25 * np.sin(y / 7) * np.sin(np.arctan2(v, u) * 20)
    return ((part != RED) * np.exp(-((s - 0.92) / 0.08) ** 2) * cells
            + (part != REST) * 0.6 * np.exp(-((s - 0.62) / 0.08) ** 2))


class SceneRig(SimulatedRig):
    """Camera, lasers and rotation axis of a rig looking at the test scene."""

    landmarks = LANDMARKS
    light_sheet = "Simulation: test scene"

    def __init__(self, noise: float = 0.01, seed: int = 0, dtype=np.uint16):
        super().__init__(n_x=2, size=4, noise=noise, seed=seed, dtype=dtype)
        self._ref = 1.0
        rng = np.random.default_rng(seed)
        self._flat = _flat_targets(rng)
        # Beads in the capillary: (y, u, v) and brightness.
        r, a = 240 * np.sqrt(rng.random(40)), 2 * np.pi * rng.random(40)
        self._beads = np.stack([rng.uniform(-1750, -1050, 40),
                                r * np.cos(a), r * np.sin(a)])
        self._bead_peak = rng.uniform(0.5, 1.0, 40)

    def describe(self) -> str:
        return "test scene"

    def section(self, y, x, z=0.0, part=ALL):
        """Brightness of the capillary (without beads) at the lab position
        ``y`` along it, ``x`` across and ``z`` above the axis, in um.
        ``part``: what glows, see ``GLOWS``."""
        t = np.radians(self._angle)
        u, v = np.cos(t) * x + np.sin(t) * z, -np.sin(t) * x + np.cos(t) * z
        r = np.hypot(u, v)
        out = 0.06 * np.clip((R_CAP - r) / PX_UM + 0.5, 0, 1)
        out = out + 0.12 * np.exp(-((r - R_CAP + 12) / 8) ** 2)
        if np.any(np.abs(y) < 450):
            out = out + 0.8 * _polyp(y, u, v, part)
        if np.any(np.abs(y - 1400) < 300):
            out = out + 0.8 * _larva(y, u, v, part)
        return out

    def _capillary(self, y, x, part=ALL):
        """What the light sheet shows of it, for image axes ``y`` and ``x``."""
        yy, xx = y[:, None], x[None, :]
        out = (0.5 * self.section(yy, xx, 0.0, part)
               + 0.25 * self.section(yy, xx, SHEET_UM * 1.41, part)
               + 0.25 * self.section(yy, xx, -SHEET_UM * 1.41, part))
        t = np.radians(self._angle)
        by, u, v = self._beads
        bx, bz = np.cos(t) * u - np.sin(t) * v, np.sin(t) * u + np.cos(t) * v
        s2 = 2 * 8.0 ** 2
        peak = self._bead_peak * np.exp(-bz ** 2 / (s2 + 2 * SHEET_UM ** 2))
        if part != ALL:
            peak = peak * (np.arange(len(peak)) % 2 == part - RED)
        return out + (np.exp(-(yy - by) ** 2 / s2) * peak) @ np.exp(-(xx.T - bx) ** 2 / s2).T

    def get_frame(self) -> np.ndarray:
        at = ({"X": 0.0, "Y": 0.0, "Z": Z_CAP} if self.stage is None
              else self.stage.position())
        power = {}
        for channel, value in self._lines.items():
            part = GLOWS.get(channel, ALL)
            power[part] = power.get(part, 0) + value / 255.0
        frame = np.zeros((FIELD_PX, FIELD_PX))
        for part, value in power.items():
            if value:
                frame += value * self.render(at["X"], at["Y"], at["Z"], part=part)
        return self._digitise(frame)

    def render(self, x0, y0, z0=None, n=FIELD_PX, part=ALL) -> np.ndarray:
        """The ``n`` x ``n`` px image around (x0, y0) at focus height ``z0``;
        with None everything is sharp."""
        from scipy.ndimage import gaussian_filter, map_coordinates

        # Rendered larger than the image, so blur from outside comes in too.
        pad = 24
        offs = (np.arange(n + 2 * pad) - (n + 2 * pad - 1) / 2.0) * PX_UM
        x, y = x0 + offs, y0 - offs

        parts = {}
        rows, cols = (HALF_UM - y) / PX_UM - 0.5, (x + HALF_UM) / PX_UM - 0.5
        size = 2 * HALF_UM / PX_UM
        if rows[0] < size and rows[-1] > 0 and cols[0] < size and cols[-1] > 0:
            grid = np.meshgrid(rows, cols, indexing="ij")
            for z, img in self._flat.items():
                parts[z] = map_coordinates(img, grid, order=1, mode="constant")
        if x[0] < R_CAP and x[-1] > -R_CAP:
            parts[Z_CAP] = parts.get(Z_CAP, 0) + self._capillary(y, x, part)

        out = np.zeros((len(y), len(x)))
        for z, part in parts.items():
            blur = 0.0 if z0 is None else 0.4 * abs(z0 - z) / PX_UM
            out += gaussian_filter(part, blur, truncate=3.0) if blur > 0.05 else part
        return out[pad:-pad, pad:-pad]
