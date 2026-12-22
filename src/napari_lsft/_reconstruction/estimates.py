"""Parts of the fusion's image model that are measured in the data."""

from dataclasses import replace

import numpy as np
from scipy.ndimage import binary_dilation, gaussian_filter

from .fusion_gpu import fuse_on_gpu
from .settings import FusionSettings


def estimate_scatter(g, thr=0.3, n_views=30):
    """Scattered light in the frames: (strength, sigma px).

    Next to the sample a frame should be dark; what is there (above the
    camera offset, which must be off already) is light scattered out of the
    sample. Over the pixels more than 3 px away from it, the frame is fitted
    as ``strength * blur(sample part of the frame, sigma) + constant`` for a
    range of widths; the best width and its strength are returned. In
    simulation (15 %, sigma 12 px) this gave 13 %, 12 px.

    ``g`` is ``(n_x, n_angles, n_y)``.
    """
    n_x, n_angles, n_y = g.shape
    views = np.linspace(0, n_angles - 1, min(n_views, n_angles)).astype(int)
    cands = [n_y * q for q in (0.03, 0.05, 0.08, 0.12, 0.17, 0.25)]
    rss = []; strength = []
    prep = []
    for k in views:
        img = np.asarray(g[:, k, :], dtype=np.float64)
        sm = gaussian_filter(img, 1.5)
        ins = sm > thr * np.percentile(sm, 99.5)
        out = ~binary_dilation(ins, iterations=3)
        if out.sum() > 20:
            prep.append((img, ins, out))
    if not prep:
        return (0.0, 0.0)
    for sg in cands:
        AtA = np.zeros((2, 2)); Atb = np.zeros(2); btb = 0.0
        for img, ins, out in prep:
            B = gaussian_filter(img * ins, sg, mode="constant")[out]; b = img[out]
            A = np.vstack([B, np.ones_like(B)]).T
            AtA += A.T @ A; Atb += A.T @ b; btb += b @ b
        coef = np.linalg.lstsq(AtA, Atb, rcond=None)[0]
        rss.append(btb - 2 * coef @ Atb + coef @ AtA @ coef); strength.append(coef[0])
    k = int(np.argmin(rss))
    if strength[k] <= 0.01:
        return (0.0, 0.0)
    return (float(min(strength[k], 2.0)), float(cands[k]))


def estimate_attenuation(cp, g, angles, offset, sheet_sigma, init, settings: FusionSettings,
                         reverse_rotation, n_slices=12, n_passes=6, max_angles=90,
                         scale=1.0,
                         progress_callback=None):
    """Tissue attenuation (1/px) and its geometry from the data.

    Short fusions of a thin slab through the brightest part of the sample,
    with at most ``max_angles`` evenly spread views, for a range of
    attenuations: the one the data fit best wins. Light lost in the tissue
    makes a view darker on the side away from the sheet and the camera; no
    sample without attenuation can explain that in every view at once, so
    the misfit has a clear minimum. The two geometry switches are then
    tried at that value.

    ``scale``: how much smaller the frames were made. The attenuations tried
    are the same per full-resolution pixel; values in and out are per pixel
    of ``g``.

    Returns a dict: ``mu``, ``sheet_from_high``, ``camera_flip`` and
    ``table`` (tried settings and their relative misfit).
    """
    n_x, n_angles, n_y = g.shape
    prof = g.sum(axis=(1, 2))
    n_s = min(n_slices, n_x)
    xc = int(np.argmax(np.convolve(prof, np.ones(n_s), mode="valid"))) if n_x > n_s else 0
    xr = (xc, xc + n_s)
    step = max(1, int(np.ceil(n_angles / max_angles)))
    sel = np.arange(0, n_angles, step)
    gg = g[:, sel, :]; aa = np.asarray(angles)[sel]
    table = []
    grid = [mu / scale for mu in (0.0, 0.01, 0.02, 0.03, 0.045, 0.065, 0.09)]
    n_runs = [len(grid) + 3]  # grows if a geometry switch wins
    if progress_callback:
        progress_callback(0, n_runs[0])

    short = FusionSettings(iterations=n_passes, subsets=3, background=settings.background)

    def misfit(mu, high, flip):
        st = {}
        fuse_on_gpu(cp, gg, aa, offset, sheet_sigma, init,
                    replace(short, optics=replace(settings.optics, attenuation=mu,
                                                  sheet_from_high=high, camera_flip=flip)),
                    reverse_rotation, stats=st, x_range=xr, slab=n_s)
        table.append((mu, high, flip, st["residual"]))
        if progress_callback:
            progress_callback(len(table), n_runs[0])
        return st["residual"]

    errs = [misfit(m, False, False) for m in grid]
    k = int(np.argmin(errs))
    high = flip = False
    if grid[k] > 0:
        best = errs[k]
        for h_, f_ in ((True, False), (False, True), (True, True)):
            e = misfit(grid[k], h_, f_)
            if e < best * 0.995:
                best, high, flip = e, h_, f_
        if (high, flip) != (False, False):
            n_runs[0] += len(grid) - 1
            errs = [misfit(m, high, flip) if m != grid[k] else best for m in grid]
            k = int(np.argmin(errs))
    else:
        n_runs[0] = len(grid)
    if progress_callback:
        progress_callback(n_runs[0], n_runs[0])
    mu = grid[k]
    if 0 < k < len(grid) - 1:
        # Parabola through the three best points (uneven grid).
        x = np.array(grid[k - 1:k + 2]); y = np.array(errs[k - 1:k + 2])
        A = np.vstack([x ** 2, x, np.ones(3)]).T
        a2, a1, _ = np.linalg.solve(A, y)
        if a2 > 0:
            mu = float(np.clip(-a1 / (2 * a2), x[0], x[2]))
    return {"mu": float(mu), "sheet_from_high": high, "camera_flip": flip, "table": table}
