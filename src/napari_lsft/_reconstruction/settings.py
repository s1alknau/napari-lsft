"""The multi-view fusion's settings, in one place with their meaning."""

from dataclasses import dataclass, field, replace
from typing import Optional, Union

import numpy as np


@dataclass(frozen=True)
class Optics:
    """What blurs and dims the images, beyond the sheet's thickness.

    0 = not modelled. Lengths are in
    detector pixels at full resolution; ``scaled`` converts them.
    """

    #: In-focus blur of the objective (Gaussian sigma).
    det_blur_px: float = 0.0
    #: NA of the objective: sheet parts off the focal plane are blurred more
    #: (defocus, sigma ~ NA/1.33 * distance / 2).
    det_na: float = 0.0
    #: Loss of light in the tissue per pixel of path (1/px), on the sheet's
    #: way in and the fluorescence's way out. "auto" measures it and the two
    #: switches below in the data (``estimates.estimate_attenuation``).
    attenuation: Union[float, str] = 0.0
    #: The sheet enters from the high-index side of the detector rows.
    sheet_from_high: bool = False
    #: The camera is on the other side of the sheet than assumed. Try both
    #: switches if the attenuation makes things worse.
    camera_flip: bool = False
    #: The sheet's shape as measured with beads: thinnest at ``sheet_waist``
    #: px from the axis along the detector rows, widening like a focused beam
    #: with Rayleigh length ``sheet_rayleigh`` (0 = the same everywhere).
    sheet_rayleigh: float = 0.0
    sheet_waist: float = 0.0

    def scaled(self, scale: float) -> "Optics":
        """The same optics in the pixels of frames made ``scale`` times
        smaller. The NA is a ratio and stays."""
        return replace(
            self,
            det_blur_px=self.det_blur_px * scale,
            attenuation=(self.attenuation if self.attenuation == "auto"
                         else self.attenuation / scale),
            sheet_rayleigh=self.sheet_rayleigh * scale,
            sheet_waist=self.sheet_waist * scale)


@dataclass(frozen=True)
class FusionSettings:
    """How the multi-view fusion runs (Richardson-Lucy, from the direct
    result): sharper than the sheet is thick, much slower.

    Measured on the simulated polyp with all disturbances (correlation /
    detail): 15 passes x 2 subsets 0.848 / 0.28, 15 x 4 0.855 / 0.34, 15 x 8
    0.858 / 0.38 in the same time; 25 x 8 0.865, 40 x 8 0.871 at 1.6x and
    2.5x the time. Subsets cost almost nothing, passes cost time. At full
    resolution (1000 x 1000 x 1000, 360 angles) 15 passes are roughly 2-3 h on
    a 4 GB RTX A500 with background and view registration on.
    """

    #: Sheet thickness (FWHM) in detector pixels at full resolution: thickness
    #: in um divided by the pixel size in the sample in um.
    sheet_fwhm_px: float = 0.0
    #: Passes over all angles, and ordered subsets of the angles per pass.
    iterations: int = 15
    subsets: int = 8
    #: Weight of the smoothing that keeps noise from growing over the passes.
    smoothing: float = 0.006
    #: "tv": total variation, keeps edges. "hessian": keeps small round
    #: objects and ramps, no staircase.
    regularizer: str = "tv"
    #: Extrapolate along the last update (Biggs-Andrews): faster but grainier
    #: (detail 0.65 instead of 0.70 in simulation), hence off.
    accelerate: bool = False
    #: Take off the camera offset (darkest pixels of each frame) and model a
    #: smooth background per view.
    background: bool = False
    #: Scattered light: a broadly blurred copy of each view, its strength and
    #: width measured next to the sample. Use with ``background``.
    scatter: bool = False
    #: Refine every view's position, in the sheet and across it, against the
    #: estimate during the fusion.
    register_views: bool = False
    #: Those positions, already known from all colours of the scan together:
    #: (rows of the slabs' centres, px shifts (slabs, views, 2)), full size.
    view_shifts: Optional[tuple] = field(default=None, compare=False, repr=False)
    #: The result is the same on both, the GPU is faster on large images.
    #: "gpu" (CUDA, through CuPy), "cpu", or "auto": GPU if there is one.
    device: str = "auto"
    optics: Optics = field(default_factory=Optics)

    def scaled(self, scale: float) -> "FusionSettings":
        """For frames made ``scale`` times smaller (see ``Optics.scaled``)."""
        known = self.view_shifts
        if known is not None:
            known = np.asarray(known[0]) * scale, np.asarray(known[1]) * scale
        return replace(self, sheet_fwhm_px=float(self.sheet_fwhm_px) * scale,
                       view_shifts=known,
                       optics=self.optics.scaled(scale))

    def __post_init__(self):
        if self.device not in ("auto", "gpu", "cpu"):
            raise ValueError(f"device must be auto, gpu or cpu, not {self.device!r}")
        if self.regularizer not in ("tv", "hessian"):
            raise ValueError(f"regularizer must be tv or hessian, not {self.regularizer!r}")
