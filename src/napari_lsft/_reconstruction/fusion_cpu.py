"""The fusion on the CPU: sheet thickness and total variation only."""

import concurrent.futures

import numpy as np
from scipy.ndimage import map_coordinates

from .settings import FusionSettings

EPS = 1e-9


def _scatter_bilinear(n: int, ii: np.ndarray, jj: np.ndarray, vals: np.ndarray) -> np.ndarray:
    """Adjoint of bilinear sampling: spread vals onto an n x n grid."""
    i0 = np.floor(ii).astype(np.int64); j0 = np.floor(jj).astype(np.int64)
    fi = ii - i0; fj = jj - j0
    out = np.zeros(n * n)
    for di, dj, w in ((0, 0, (1 - fi) * (1 - fj)), (1, 0, fi * (1 - fj)),
                      (0, 1, (1 - fi) * fj), (1, 1, fi * fj)):
        a = i0 + di; b = j0 + dj
        ok = (a >= 0) & (a < n) & (b >= 0) & (b < n)
        out += np.bincount(a[ok] * n + b[ok], weights=(vals * w)[ok], minlength=n * n)
    return out.reshape(n, n)


def _tv_divergence(u: np.ndarray) -> np.ndarray:
    """Minus the gradient of the total variation (of u scaled to mean 1)."""
    u = u / (u.mean() + EPS)
    gx = np.diff(u, axis=0, append=u[-1:]); gy = np.diff(u, axis=1, append=u[:, -1:])
    gz = np.diff(u, axis=2, append=u[:, :, -1:])
    m = np.sqrt(gx * gx + gy * gy + gz * gz + 1e-6)
    px, py, pz = gx / m, gy / m, gz / m
    return (np.diff(px, axis=0, prepend=np.zeros_like(px[:1]))
            + np.diff(py, axis=1, prepend=np.zeros_like(py[:, :1]))
            + np.diff(pz, axis=2, prepend=np.zeros_like(pz[:, :, :1])))


def fuse_on_cpu(g, angles, offset, sheet_sigma, init, settings: FusionSettings,
                reverse_rotation=False, n_workers=4, progress_callback=None) -> np.ndarray:
    """See :func:`.fusion.fuse_volume`; ``g`` is ``(n_x, n_angles, n_y)``."""
    n_x, n_angles, n_y = g.shape
    N = init.shape[1]
    # Here every update uses all angles at once; give it the same number of
    # updates the subsets would have made.
    n_iter = int(settings.iterations) * max(1, int(settings.subsets))

    scale = n_y / N
    c = (N - 1) / 2.0
    z_sign = 1.0 if reverse_rotation else -1.0
    sig = max(float(sheet_sigma), 0.0)
    if sig < 0.3:
        s = np.array([0.0]); w = np.array([1.0])
    else:
        half = int(np.ceil(3 * sig / scale))
        s = np.arange(-half, half + 1) * scale
        w = np.exp(-0.5 * (s / sig) ** 2); w /= w.sum()
    r = np.arange(n_y) - (n_y / 2.0 + offset)
    pts = []  # where the sheet's samples of every view lie in a slice
    for th in angles:
        d = (np.cos(th), z_sign * np.sin(th)); nv = (-z_sign * np.sin(th), np.cos(th))
        ii = (r[:, None] * d[0] + s[None, :] * nv[0]) / scale + c
        jj = (r[:, None] * d[1] + s[None, :] * nv[1]) / scale + c
        pts.append((ii.ravel(), jj.ravel(), ii.shape))

    def forward(f2, k):
        ii, jj, sh = pts[k]
        return map_coordinates(f2, [ii, jj], order=1, mode="constant", cval=0.0).reshape(sh) @ w

    def adjoint(h, k):
        ii, jj, _ = pts[k]
        return _scatter_bilinear(N, ii, jj, (h[:, None] * w[None, :]).ravel())

    nrm = sum(adjoint(np.ones(n_y), k) for k in range(n_angles))
    gmax = max(float(g.max()) * 1e-6, EPS)

    def rl_factor(ix, vol):
        f2 = vol[ix]; num = np.zeros((N, N))
        for k in range(n_angles):
            num += adjoint(g[ix, k] / (forward(f2, k) + gmax), k)
        return ix, num

    f = np.clip(np.asarray(init, dtype=np.float64), 0, None)
    f += 1e-3 * max(f.mean(), EPS)
    f_prev = None; step_prev = None
    num = np.zeros_like(f)
    for it in range(n_iter):
        y = f
        if settings.accelerate and f_prev is not None:
            step = f - f_prev
            if step_prev is not None:
                a = float(np.sum(step * step_prev) / (np.sum(step_prev * step_prev) + EPS))
                y = np.clip(f + min(max(a, 0.0), 0.7) * step, 0, None)
            step_prev = step
        with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as ex:
            for ix, nm in ex.map(lambda i: rl_factor(i, y), range(n_x)):
                num[ix] = nm
        den = nrm[None, :, :]
        if settings.smoothing > 0:
            den = den * np.clip(1.0 - settings.smoothing * _tv_divergence(y), 0.2, None)
        upd = np.where(nrm[None] > EPS, num / np.maximum(den, EPS), 1.0)
        f_prev = f
        # Bounded steps: where the model predicts ~0 but the data is not, the
        # ratio explodes (and acceleration can feed that back).
        f = np.nan_to_num(y * np.clip(upd, 0.0, 5.0), nan=0.0, posinf=0.0)
        if progress_callback:
            progress_callback(it + 1, n_iter)
    return f.astype(np.float32)
