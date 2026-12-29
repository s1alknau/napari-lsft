"""
Hardware-free LSFT rig for testing the acquisition and reconstruction path.

:class:`SimulatedRig` stands in for *both* halves of an acquisition: it
implements the :class:`~napari_lsft._devices.lsft_board.ESP32Controller` methods used by
:func:`~napari_lsft._acquire.acquire_stack` and the
:class:`~napari_lsft._devices.camera.FrameSource` interface. It needs no camera, no
ESP32 and no running ImSwitch::

    from napari_lsft._acquire import acquire_stack
    from napari_lsft._devices.simulate import SimulatedRig

    rig = SimulatedRig()
    stack = acquire_stack(rig, rig, n_angles=90, auto_galvo=False)

Each frame is what a light sheet sees: a thin section of the rotated phantom
through the rotation axis (not a projection -- that would be OPT). The stack
therefore reconstructs back into the phantom, so a round trip exercises the
geometry (rotation direction, centring, axis order), not just the plumbing.

The rig can also be imperfect on purpose -- axis off the detector centre,
axis tilted against the pixel columns, the sample wobbling against the axis
-- so the corrections in :mod:`napari_lsft._reconstruction` can be checked
against a known answer.
"""

from __future__ import annotations

import numpy as np

from .camera import FrameSource


def make_phantom(n_x: int = 48, size: int = 96, seed: int = 0) -> np.ndarray:
    """Build a ``(n_x, size, size)`` phantom of blobs in a cylinder.

    The cylinder stands in for the capillary; the blobs are off-centre and of
    differing size so that a mirrored or mis-centred reconstruction is visible
    rather than plausible.
    """
    rng = np.random.default_rng(seed)
    x = np.arange(n_x)[:, None, None]
    y = np.arange(size)[None, :, None]
    z = np.arange(size)[None, None, :]
    c = (size - 1) / 2.0

    vol = np.zeros((n_x, size, size), dtype=np.float32)

    # Faint capillary: a cylinder along X, so every slice looks alike.
    r2 = (y - c) ** 2 + (z - c) ** 2
    vol += 0.15 * (r2 < (0.42 * size) ** 2)

    # Bright asymmetric blobs, deliberately off-centre.
    for _ in range(6):
        bx = rng.uniform(0.15, 0.85) * n_x
        by = c + rng.uniform(-0.25, 0.25) * size
        bz = c + rng.uniform(-0.25, 0.25) * size
        rx = rng.uniform(0.04, 0.10) * n_x
        rr = rng.uniform(0.04, 0.09) * size
        d2 = ((x - bx) / rx) ** 2 + ((y - by) / rr) ** 2 + ((z - bz) / rr) ** 2
        vol += rng.uniform(0.6, 1.0) * np.exp(-d2)

    return vol


class SimulatedRig(FrameSource):
    """A virtual capillary on a rotation stage, imaged by a virtual camera.

    Parameters
    ----------
    n_x, size : int
        Phantom shape; frames come out as ``(n_x, size)``, i.e. the
        ``(n_x, n_y_lab)`` layout the reconstruction expects.
    noise : float
        Gaussian read noise as a fraction of the peak signal (0 = off).
    dtype : numpy dtype
        Frame dtype; the default uint16 matches a real camera.
    sheet_sigma : float
        Light-sheet half-thickness (Gaussian sigma) in voxels.
    axis_offset : float
        Rotation axis position relative to the detector centre, in pixels
        along ``n_y_lab``.
    axis_tilt : float
        Change of that position per detector row (pixels per row): the axis
        is not parallel to the pixel columns.
    wobble : float
        Amplitude, in voxels, of a smooth movement of the sample against the
        axis that is *not* a rigid rotation (a worn bearing, a loose coupling).
        It moves the sample both within the sheet and across it.
    jitter : float
        Random per-frame movement of the same kind, in voxels (sigma).
    det_sigma : float
        Blur of the detection optics within the image (Gaussian sigma, px).
    sheet_rayleigh : float
        The sheet is thinnest at the centre of the field and widens towards
        the edges like a focused beam: sigma(y) = sheet_sigma *
        sqrt(1 + (y / sheet_rayleigh)^2), y in px from the centre (0 = the
        same thickness everywhere).
    offset, haze, haze_sigma : float
        Camera offset (fraction of full scale, added to every pixel) and
        scattered light: a fraction ``haze`` of the image, blurred by
        ``haze_sigma`` px, added on top.
    det_na : float
        NA of the objective: sheet parts off the focal plane are blurred
        more (defocus, sigma ~ NA/1.33 * distance / 2).
    attenuation : float
        Loss of light in the tissue per voxel of path (1/voxel). The sheet
        enters from the low-Y side of the frame and the fluorescence leaves
        towards the camera; both paths are attenuated where the sample is
        (``volume > 2 % of its maximum``).
    """

    #: The entry of the reconstruction panel's light sheets that fits its scans.
    light_sheet = "Simulation: small phantom"
    exposes_on_request = True

    def __init__(self, n_x: int = 48, size: int = 96, noise: float = 0.01,
                 seed: int = 0, dtype=np.uint16, sheet_sigma: float = 1.0,
                 axis_offset: float = 0.0, axis_tilt: float = 0.0,
                 wobble: float = 0.0, jitter: float = 0.0,
                 det_sigma: float = 0.0, attenuation: float = 0.0,
                 det_na: float = 0.0, sheet_rayleigh: float = 0.0,
                 offset: float = 0.0, haze: float = 0.0, haze_sigma: float = 12.0):
        self._volume = make_phantom(n_x, size, seed)
        self._sheet_sigma = float(sheet_sigma)
        self._axis_offset = float(axis_offset)
        self._axis_tilt = float(axis_tilt)
        self._wobble = float(wobble)
        self._jitter = float(jitter)
        self._det_sigma = float(det_sigma)
        self._attenuation = float(attenuation)
        self._det_na = float(det_na)
        self._sheet_rayleigh = float(sheet_rayleigh)
        self._offset = float(offset)
        self._haze = float(haze)
        self._haze_sigma = float(haze_sigma)
        self._support = None
        # Fixed full-scale reference: the brightest voxel at full laser
        # power. Every frame is digitised against this one constant, so
        # sections stay on a common intensity scale across angles -- which
        # the reconstruction depends on. Normalising per frame would flatten
        # the angular contrast and stretch pure noise to full scale.
        ref = float(self._volume.max())
        self._ref = ref if ref > 0 else 1.0
        self._angle = 0.0
        self._lines = {}  # laser channel: power
        self._sheet = False
        self._noise = float(noise)
        self._dtype = np.dtype(dtype)
        self._rng = np.random.default_rng(seed + 1)
        self.position = {"X": 0.0, "Y": 0.0, "Z": 0.0}
        #: A SimulatedStage that shifts and defocuses the images.
        self.stage = None

    # ---- FrameSource ----
    def open(self) -> "SimulatedRig":
        return self

    def wobble_at(self, angle_deg: float):
        """The sample's movement against the axis at this angle, (dy, dz) in
        voxels: smooth, at two and three times the rotation frequency, so it
        is not something a rigid rotation could produce."""
        t = np.radians(angle_deg)
        return (self._wobble * np.sin(3 * t + 0.7),
                self._wobble * np.cos(2 * t + 0.3))

    def get_frame(self) -> np.ndarray:
        """Light-sheet section of the phantom at the current rotation angle."""
        from scipy.ndimage import map_coordinates, rotate, shift

        # Rotate the sample in the (Y, Z) plane about the volume centre.
        rotated = rotate(self._volume, self._angle, axes=(1, 2), reshape=False,
                         order=1, mode="constant", cval=0.0)
        # Imperfect rotation: the sample also moves against the axis.
        dy, dz = self.wobble_at(self._angle)
        if self._jitter > 0:
            dy += self._rng.normal(0.0, self._jitter)
            dz += self._rng.normal(0.0, self._jitter)
        if dy or dz:
            rotated = shift(rotated, (0.0, dy, dz), order=1, mode="constant")
        # The sheet: a thin Gaussian slab at the centre of Z (the plane that
        # contains the axis), seen face-on by the camera.
        n_z = rotated.shape[2]
        z = np.arange(n_z) - (n_z - 1) / 2.0
        n_yr = rotated.shape[1]
        yy = np.arange(n_yr) - (n_yr - 1) / 2.0
        sig_y = np.full(n_yr, max(self._sheet_sigma, 1e-3))
        if self._sheet_rayleigh > 0:
            sig_y = sig_y * np.sqrt(1.0 + (yy / self._sheet_rayleigh) ** 2)
        w = np.exp(-0.5 * (z[None, :] / sig_y[:, None]) ** 2)      # (n_y, n_z)
        if self._attenuation > 0:
            from scipy.ndimage import gaussian_filter
            vol = self._volume
            if self._support is None or self._support.shape != vol.shape:
                self._support = (gaussian_filter(vol, 1.5) > 0.02 * vol.max()).astype(np.float32)
            mu = self._attenuation * self._support
            mu = rotate(mu, self._angle, axes=(1, 2), reshape=False,
                        order=1, mode="constant", cval=0.0)
            if dy or dz:
                mu = shift(mu, (0.0, dy, dz), order=1, mode="constant")
            # Sheet path: along +Y up to the voxel; emission path: along Z
            # to the camera on the high-Z side.
            path = (np.cumsum(mu, axis=1) - 0.5 * mu
                    + np.cumsum(mu[:, :, ::-1], axis=2)[:, :, ::-1] - 0.5 * mu)
            rotated = rotated * np.exp(-path)
        w = w / w.sum(axis=1, keepdims=True)
        if self._det_na > 0:
            # Each plane of the sheet with its own blur (defocus).
            from scipy.ndimage import gaussian_filter
            frame = np.zeros(rotated.shape[:2])
            for iz in np.nonzero(w.max(axis=0) > 1e-4)[0]:
                sg = np.hypot(self._det_sigma, self._det_na / 1.33 * abs(z[iz]) / 2.0)
                frame += gaussian_filter(rotated[:, :, iz] * w[None, :, iz], sg, mode="constant")
        else:
            frame = np.einsum("xyz,yz->xy", rotated, w)
            if self._det_sigma > 0:
                from scipy.ndimage import gaussian_filter
                frame = gaussian_filter(frame, self._det_sigma, mode="constant")
        # Axis not at the detector centre, and not parallel to its columns:
        # row x shows the axis at axis_offset + axis_tilt * (x - centre).
        if self._axis_offset or self._axis_tilt:
            n_x, n_y = frame.shape
            xs = np.arange(n_x)[:, None]
            ys = np.arange(n_y)[None, :]
            sh = self._axis_offset + self._axis_tilt * (xs - (n_x - 1) / 2.0)
            frame = map_coordinates(
                frame, [np.broadcast_to(xs, (n_x, n_y)), ys - sh],
                order=1, mode="constant", cval=0.0)

        if self.stage is not None:  # 10 um per pixel, 1 px blur per 10 um
            from scipy.ndimage import gaussian_filter
            at = self.stage.position()
            # The stage position is the point in the image centre: X + looks
            # further right, Y + further up (as in the test scene).
            frame = shift(frame, (at["Y"] / 10.0, -at["X"] / 10.0), order=1,
                          mode="constant")
            frame = gaussian_filter(
                frame, abs(at["Z"] - self.stage.focus_um) / 10.0, mode="constant")

        if self._haze > 0:
            from scipy.ndimage import gaussian_filter
            frame = frame + self._haze * gaussian_filter(frame, self._haze_sigma, mode="constant")
        # Illumination: no laser, no signal. Keeps the control path honest.
        return self._digitise(frame * (self._laser / 255.0))

    @property
    def _laser(self) -> int:
        """Power of all lines together."""
        return sum(self._lines.values())

    @property
    def display_range(self):
        """Fixed contrast for the live view: darkness stays dark."""
        top = np.iinfo(self._dtype).max * 0.9 if self._dtype.kind in "ui" else self._ref
        return (0.0, float(top))

    def _digitise(self, frame) -> np.ndarray:
        """Camera offset, noise and the camera's number format."""
        if self._offset > 0:
            frame = frame + self._offset * self._ref
        if self._noise > 0:
            frame = frame + self._rng.normal(
                0.0, self._noise * self._ref, frame.shape
            )

        if self._dtype.kind in "ui":
            info = np.iinfo(self._dtype)
            frame = frame / self._ref * (info.max * 0.9)
            frame = np.clip(frame, 0, info.max)
        return frame.astype(self._dtype)

    def close(self) -> None:
        self._lines.clear()
        self._sheet = False

    # ---- ESP32Controller stand-in ----
    def connect(self):
        return self

    @property
    def is_connected(self) -> bool:
        return True

    def set_laser(self, value: int, channel: int = 1):
        self._lines[channel] = int(value)

    def laser_on(self, value: int = 128, channel: int = 1):
        self.set_laser(value, channel)

    def laser_off(self, channel: int = 1):
        self.set_laser(0, channel)

    def light_sheet_on(self, frequency: float = 10, amplitude: float = 1,
                       offset: float = 0, channel: int = 1, value=None):
        self._sheet = True

    def light_sheet_off(self, channel: int = 1):
        self._sheet = False

    def rotate(self, degrees: float, speed: int = 15000,
               blocking: bool = True) -> float:
        self._angle += float(degrees)
        return self._angle

    @property
    def rotation_position(self) -> float:
        return self._angle

    def zero_rotation(self):
        self._angle = 0.0

    def move_xyz(self, x=0, y=0, z=0, speed=(10000, 10000, 10000),
                 is_absolute=False, blocking=True):
        for axis, d in (("X", x), ("Y", y), ("Z", z)):
            self.position[axis] = float(d) if is_absolute else self.position[axis] + float(d)

    def stop(self, axis=None):
        pass
