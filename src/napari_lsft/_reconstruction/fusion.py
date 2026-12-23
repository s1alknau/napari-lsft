"""
Multi-view fusion (sheet-aware Richardson-Lucy) of the whole volume.

The direct reconstruction takes each frame as an infinitely thin section. A
real sheet has a thickness: every detector pixel sums the sample over a
Gaussian band across the sheet. In-plane the frame is sharp (the objective),
across the sheet it is blurred -- and the "across" direction turns with the
angle. Over a full set of angles every point is seen sharply in some
directions and blurred in others, so modelling the blur and inverting it
recovers detail finer than the sheet.

All slices are updated together: the smoothing works in 3D (neighbouring
slices pull each other into line; slice by slice they converged separately,
which left bright stripes) and the acceleration factor is one number for the
whole volume.
"""

from dataclasses import replace
from typing import Optional

import numpy as np
from scipy.ndimage import shift as nd_shift

from .estimates import estimate_attenuation, estimate_scatter
from .fusion_cpu import fuse_on_cpu
from .fusion_gpu import fuse_on_gpu, gpu_name, import_cupy
from .settings import FusionSettings


def _straighten(data: np.ndarray, tilt: float) -> np.ndarray:
    """``(n_x, n_angles, n_y)`` with the axis of every row where the centre
    row's is, so all slices share one geometry."""
    n_angles, n_x, n_y = data.shape
    out = np.empty((n_x, n_angles, n_y))
    for ix in range(n_x):
        dx = tilt * (ix - (n_x - 1) / 2.0)
        sino = data[:, ix, :]
        out[ix] = (nd_shift(sino, (0.0, -dx), order=1, mode="nearest")
                   if abs(dx) > 1e-3 else sino)
    return out


def _gpu_only_parts(settings: FusionSettings) -> bool:
    """Does the image model ask for something the CPU version lacks?"""
    o = settings.optics
    return (o.det_blur_px > 0 or o.det_na > 0 or o.attenuation > 0
            or o.sheet_rayleigh > 0 or settings.register_views
            or settings.regularizer != "tv")


def fuse_volume(
    data: np.ndarray,
    angles: np.ndarray,
    offset: float,
    tilt: float,
    sheet_sigma: float,
    init: np.ndarray,
    settings: FusionSettings,
    report: dict,
    reverse_rotation: bool = False,
    n_workers: int = 4,
    scale: float = 1.0,
    progress_callback=None,
    estimate_callback=None,
) -> np.ndarray:
    """Fuse a raw stack ``(n_angles, n_x, n_y)``, starting from the direct
    result ``init`` ``(n_x, N, N)``, which also sets the output size.

    ``sheet_sigma`` and the lengths in ``settings`` are in pixels of ``data``,
    which may have been made ``scale`` times smaller. What was measured goes
    into ``report``, in full-resolution pixels.
    """
    N = init.shape[1]
    g = _straighten(np.asarray(data, dtype=np.float64), tilt)
    if settings.background:
        # Camera offset: the darkest pixels of every frame.
        g = g - np.percentile(g, 2, axis=(0, 2))[None, :, None]
    g = np.clip(g, 0, None)

    scatter = (0.0, 0.0)
    if settings.scatter:
        scatter = estimate_scatter(g)
        report["scatter"] = (scatter[0], scatter[1] / scale)

    if settings.optics.attenuation == "auto":
        # The CPU version does not model it: nothing to measure then.
        cp = import_cupy() if settings.device != "cpu" else None
        if cp is None:
            found = dict(mu=0.0, sheet_from_high=settings.optics.sheet_from_high,
                         camera_flip=settings.optics.camera_flip)
        else:
            found = estimate_attenuation(cp, g, angles, offset, sheet_sigma, init,
                                         settings, reverse_rotation, scale=scale,
                                         progress_callback=estimate_callback)
            report["attenuation"] = dict(
                found, mu=found["mu"] * scale,
                table=[(mu * scale, *rest) for mu, *rest in found["table"]])
        settings = replace(settings, optics=replace(
            settings.optics, attenuation=found["mu"],
            sheet_from_high=found["sheet_from_high"], camera_flip=found["camera_flip"]))

    if progress_callback:
        progress_callback(0, 1)
    result = None
    if settings.device != "cpu":
        result = _try_gpu(g, angles, offset, sheet_sigma, init, settings,
                          reverse_rotation, scatter, report, progress_callback)
    if result is None:
        report.setdefault("device", "CPU")
        if _gpu_only_parts(settings):
            report["device"] += ("; objective, attenuation, sheet shape, registration and "
                                 "Hessian need the GPU, not modelled")
        result = fuse_on_cpu(g, angles, offset, sheet_sigma, init, settings,
                             reverse_rotation, n_workers, progress_callback)

    # Outside the circle the detector covered at every angle: nothing.
    n_y = g.shape[2]
    mid_y = n_y / 2.0 + offset
    at = (np.arange(N) - (N - 1) / 2.0) * (n_y / N)
    yy, zz = np.meshgrid(at, at, indexing="ij")
    result[:, np.hypot(yy, zz) > max(1.0, min(mid_y, n_y - 1 - mid_y))] = 0.0
    return result


class GpuLost(RuntimeError):
    """The GPU cannot be used any more by this process."""


def gpu_lost(error: Exception) -> bool:
    """After these errors CUDA refuses all further work in this process."""
    return any(name in str(error).upper().replace(" ", "_") for name in (
        "ILLEGAL_ADDRESS", "LAUNCH_FAILED", "LAUNCH_TIMEOUT", "CONTEXT_IS_DESTROYED",
        "HARDWARE_STACK_ERROR", "ECC_UNCORRECTABLE", "CUDA_ERROR_UNKNOWN"))


def _try_gpu(g, angles, offset, sheet_sigma, init, settings, reverse_rotation,
             scatter, report, progress_callback) -> Optional[np.ndarray]:
    """The result, or None if the CPU has to do it (only with "auto")."""
    chosen = settings.device == "gpu"
    cp = import_cupy()
    if cp is None:
        if chosen:
            raise RuntimeError("GPU chosen, but there is no usable CUDA GPU / CuPy")
        return None
    try:
        result = fuse_on_gpu(cp, g, angles, offset, sheet_sigma, init, settings,
                             reverse_rotation, scatter=scatter,
                             progress_callback=progress_callback)
    except Exception as e:  # noqa: BLE001 - out of GPU memory etc.
        if chosen:
            # Say so instead of a CPU run that drops half the model and
            # takes hours.
            failed = f"GPU fusion failed ({type(e).__name__}: {e})."
            if gpu_lost(e):
                raise GpuLost(f"{failed} The graphics driver stopped the calculation. The "
                              "GPU stays blocked until this program is restarted.") from e
            raise RuntimeError(f"{failed} Choose CPU to run without the GPU.") from e
        report["device"] = f"CPU (GPU failed: {type(e).__name__})"
        return None
    report["device"] = f"GPU ({gpu_name()})"
    return result
