"""
The fusion on a CUDA GPU (CuPy), with the full image model.

- :class:`_ImageModel` turns samples of the sheet into camera rows and back:
  geometry, sheet shape and objective blur. The same for the whole volume.
- :class:`_Slab` holds a few slices with everything that belongs to them:
  data, estimate, attenuation, background and the views' positions. The
  volume is worked through slab by slab so it fits a small card.
- :func:`fuse_on_gpu` cuts the volume into slabs and puts it back together.
"""

import os
import sys

import numpy as np

from .settings import FusionSettings, Optics

EPS = 1e-9


def import_cupy():
    """CuPy, if a CUDA GPU can be used; else None.

    CuPy looks for the CUDA libraries via CONDA_PREFIX, which is unset when
    the environment's python is started directly (not ``conda activate``d).
    """
    if not os.environ.get("CONDA_PREFIX") and os.path.isdir(os.path.join(sys.prefix, "conda-meta")):
        os.environ["CONDA_PREFIX"] = sys.prefix
    try:
        import cupy as cp
        cp.cuda.runtime.getDeviceCount()
        cp.zeros(1).sum()
        return cp
    except Exception:  # noqa: BLE001 - no GPU, no driver, no cupy: use the CPU
        return None


def gpu_name():
    """Name of the CUDA GPU the fusion would use, or None if there is none."""
    cp = import_cupy()
    if cp is None:
        return None
    try:
        return cp.cuda.runtime.getDeviceProperties(0)["name"].decode()
    except Exception:  # noqa: BLE001
        return "CUDA GPU"


# ---------------------------------------------------------------------------
# Smoothing
# ---------------------------------------------------------------------------

def _tv_gradient(cp, u):
    """d/du of the total variation (of u scaled to mean 1)."""
    u = u / (u.mean() + EPS)
    gx = cp.diff(u, axis=0, append=u[-1:]); gy = cp.diff(u, axis=1, append=u[:, -1:])
    gz = cp.diff(u, axis=2, append=u[:, :, -1:])
    m = cp.sqrt(gx * gx + gy * gy + gz * gz + 1e-6)
    px, py, pz = gx / m, gy / m, gz / m
    return -(cp.diff(px, axis=0, prepend=cp.zeros_like(px[:1]))
             + cp.diff(py, axis=1, prepend=cp.zeros_like(py[:, :1]))
             + cp.diff(pz, axis=2, prepend=cp.zeros_like(pz[:, :, :1])))


def _hessian_gradient(cp, u):
    """d/du of sum |Hessian| (Frobenius), u scaled to mean 1."""
    u = u / (u.mean() + EPS)
    R = cp.roll
    pairs = ((0, 1), (0, 2), (1, 2))
    d2 = [R(u, -1, a) - 2 * u + R(u, 1, a) for a in range(3)]
    mx = [R(R(u, -1, a), -1, b) - R(u, -1, a) - R(u, -1, b) + u for a, b in pairs]
    m = cp.sqrt(sum(h * h for h in d2) + 2 * sum(h * h for h in mx) + 1e-6)
    out = sum(R(h / m, -1, a) - 2 * (h / m) + R(h / m, 1, a) for a, h in enumerate(d2))
    for (a, b), h in zip(pairs, mx):
        q = 2 * h / m
        out = out + (R(R(q, 1, a), 1, b) - R(q, 1, a) - R(q, 1, b) + q)
    return out


# ---------------------------------------------------------------------------
# Image model
# ---------------------------------------------------------------------------

class _ImageModel:
    """Sheet samples <-> camera rows, for every view.

    A detector row sees the sample at ``K`` positions ``s`` across the sheet,
    weighted with its profile there. Lengths are in detector pixels.
    """

    def __init__(self, cp, angles, n_y, N, offset, sheet_sigma, optics: Optics,
                 n_subsets, reverse_rotation):
        self.cp, self.n_y, self.N, self.optics = cp, n_y, N, optics
        self.n_angles = len(angles)
        self.scale = n_y / N
        self.centre = (N - 1) / 2.0
        z_sign = 1.0 if reverse_rotation else -1.0
        self.r = np.arange(n_y) - (n_y / 2.0 + offset)
        #: Per view: direction along the detector row, and across the sheet.
        self.dirs = [((np.cos(th), z_sign * np.sin(th)), (-z_sign * np.sin(th), np.cos(th)))
                     for th in angles]
        n_sub = max(1, min(int(n_subsets), self.n_angles))
        self.subsets = [list(range(q, self.n_angles, n_sub)) for q in range(n_sub)]
        self._sheet(sheet_sigma)
        self._objective()
        self._r_gpu = cp.asarray(self.r, dtype=cp.float32)[:, None]
        self._s_gpu = cp.asarray(self.s, dtype=cp.float32)[None, :]

    def _sheet(self, sigma):
        """Sheet thickness per detector row, and the samples across it."""
        o = self.optics
        sig_r = np.full(self.n_y, float(sigma))
        if o.sheet_rayleigh > 0:
            sig_r = sig_r * np.sqrt(1.0 + ((self.r - o.sheet_waist) / o.sheet_rayleigh) ** 2)
        inside = np.abs(self.r) <= self.centre * self.scale
        sig_max = float(sig_r[inside].max() if np.any(inside) else sig_r.max())
        if sig_max < 0.3:
            s = np.array([0.0]); W = np.ones((self.n_y, 1))
        else:
            # One sample per output pixel across the sheet. Coarser sampling
            # (sigma/2) was tried: 1.6x faster but it aliases fine structure
            # (detail 0.68 -> 0.57 on the simulated polyp).
            half = int(np.ceil(3 * sig_max / self.scale))
            s = np.arange(-half, half + 1) * self.scale
            W = np.exp(-0.5 * (s[None, :] / np.maximum(sig_r[:, None], 1e-3)) ** 2)
            W /= W.sum(axis=1, keepdims=True)
        self.s, self.K = s, len(s)
        self.W = self.cp.asarray(W, dtype=self.cp.float32)      # (n_y, K)

    def _objective(self):
        """Detection blur per sheet sample: in focus, plus defocus (a disc of
        radius NA/n * |s|, sigma ~ radius / 2). Samples with nearly the same
        blur are grouped, so each group is one filter per view."""
        cp, o = self.cp, self.optics
        self.blur_groups, self.blur_reach = None, 0
        if o.det_blur_px > 0 or o.det_na > 0:
            sig_s = np.sqrt(o.det_blur_px ** 2 + (o.det_na / 1.33 * np.abs(self.s) / 2.0) ** 2)
            key = np.round(sig_s / 0.25) * 0.25
            self.blur_groups = [(float(v), cp.asarray(np.nonzero(key == v)[0]))
                                for v in np.unique(key)]
            self.blur_reach = int(np.ceil(3 * sig_s.max())) + 2

    def coords(self, k, dy=0.0, dz=0.0):
        """Slice positions of view ``k``'s samples, the view moved by
        ``dy`` in the sheet and ``dz`` across it."""
        d, nv = self.dirs[k]
        r, s = self._r_gpu + dy, self._s_gpu + dz
        ii = (r * d[0] + s * nv[0]) / self.scale + self.centre
        jj = (r * d[1] + s * nv[1]) / self.scale + self.centre
        return ii.ravel(), jj.ravel()

    def forward(self, samples):
        """(nx, n_y, K) sheet samples -> (nx, n_y) image."""
        W = self.W[None]
        if self.blur_groups is None:
            return (samples * W).sum(axis=2)
        return sum(_blur((samples[:, :, idx] * W[:, :, idx]).sum(axis=2), sigma)
                   for sigma, idx in self.blur_groups)

    def adjoint(self, image):
        """(nx, n_y) image -> (nx, n_y, K) sheet sample weights."""
        W = self.W[None]
        if self.blur_groups is None:
            return image[:, :, None] * W
        out = self.cp.empty(image.shape + (self.K,), dtype=self.cp.float32)
        for sigma, idx in self.blur_groups:
            out[:, :, idx] = _blur(image, sigma)[:, :, None] * W[:, :, idx]
        return out

    def spread(self, nx, I, J, vals, out):
        """Add samples to the slices ``out`` (nx, N, N), bilinear: the adjoint
        of reading them there."""
        import cupyx
        cp, N = self.cp, self.N
        flat = out.ravel()
        i0 = cp.floor(I).astype(cp.int64); j0 = cp.floor(J).astype(cp.int64)
        fi = I - i0; fj = J - j0
        X = cp.repeat(cp.arange(nx, dtype=cp.int64), self.n_y * self.K)
        for di, dj, ww in ((0, 0, (1 - fi) * (1 - fj)), (1, 0, fi * (1 - fj)),
                           (0, 1, (1 - fi) * fj), (1, 1, fi * fj)):
            a = i0 + di; b = j0 + dj
            ok = (a >= 0) & (a < N) & (b >= 0) & (b < N)
            cupyx.scatter_add(flat, (X * N * N + a * N + b)[ok], (vals * ww)[ok].astype(cp.float32))

    # ---- attenuation ----
    @property
    def _depth(self) -> int:
        """Positions along the camera direction that cover a whole slice."""
        return 2 * (int(np.ceil(self.centre * 1.42)) + 1) + 1

    def attenuation_factors(self, f, threshold):
        """Per view (nx, n_y, K): how much light of every sheet sample is left.

        The sample (where the direct result shows it, slightly smoothed) is
        resampled onto each view's grid of (row, depth), the paths summed up,
        and the factors kept at the sheet's samples.
        """
        from cupyx.scipy.ndimage import gaussian_filter, map_coordinates
        cp, o, n_y, T = self.cp, self.optics, self.n_y, self._depth
        nx, scale, mid = f.shape[0], self.scale, (T - 1) // 2
        depth = (np.arange(T) - mid) * scale
        at_samples = cp.asarray(np.round(self.s / scale).astype(np.int64) + mid)
        tissue = (gaussian_filter(f, 1.5) > threshold).astype(cp.float32) * float(o.attenuation)
        X = cp.repeat(cp.arange(nx, dtype=cp.float32), n_y * T)
        out = []
        for d, nv in self.dirs:
            gi, gj = ((self.r[:, None] * d[a] + depth[None, :] * nv[a]) / scale + self.centre
                      for a in (0, 1))
            m = map_coordinates(
                tissue, cp.stack([X, cp.tile(cp.asarray(gi.ravel(), dtype=cp.float32), nx),
                                  cp.tile(cp.asarray(gj.ravel(), dtype=cp.float32), nx)]),
                order=1, mode="constant", cval=0.0).reshape(nx, n_y, T)
            if o.sheet_from_high:
                way_in = cp.cumsum(m[:, ::-1], axis=1)[:, ::-1]
            else:
                way_in = cp.cumsum(m, axis=1)
            if o.camera_flip:
                way_out = cp.cumsum(m, axis=2) * scale
            else:
                way_out = cp.cumsum(m[:, :, ::-1], axis=2)[:, :, ::-1] * scale
            path = way_in + way_out - m * (0.5 + 0.5 * scale)
            out.append(cp.exp(-path[:, :, at_samples]).astype(cp.float16))
            del m, way_in, way_out, path
        return out

    # ---- memory ----
    def slab_size(self, halo, background) -> int:
        """As many slices per slab as fit: ~24 volume-sized temporaries per
        slice (update, smoothing), the sample coordinates of one angle and,
        with attenuation, its factors for every angle, the normalisation per
        subset and the full rotated grid of one angle."""
        free, _ = self.cp.cuda.Device().mem_info
        N, samples = self.N, self.n_y * self.K
        per_slice = 24 * N * N * 4 + 16 * samples * 4
        if self.optics.attenuation > 0:
            per_slice += (samples * self.n_angles * 2 + len(self.subsets) * N * N * 4
                          + 6 * self.n_y * self._depth * 4)
        if background:
            per_slice += self.n_angles * self.n_y * 4
        return int(max(4, min(64, 0.8 * free / per_slice - 2 * halo)))


def _blur(image, sigma):
    """Blur that mirrors the image at its border: the sample goes on beyond
    it, so as much light comes in as goes out. It must keep a flat image flat
    and be its own adjoint, which the normalisation (``_Slab._norms``) relies
    on: with "constant" the outermost rows went black pass by pass."""
    from cupyx.scipy.ndimage import gaussian_filter
    return gaussian_filter(image, sigma, mode="reflect") if sigma > 0 else image


# ---------------------------------------------------------------------------
# One slab
# ---------------------------------------------------------------------------

class _Slab:
    """A few slices: their data ``g`` (nx, n_angles, n_y), the estimate ``f``
    and what is refined on the way."""

    def __init__(self, model: _ImageModel, g, init, settings: FusionSettings,
                 scatter, threshold):
        cp = model.cp
        self.model, self.settings, self.nx = model, settings, g.shape[0]
        self.scatter_strength, self.scatter_sigma = (float(v) for v in scatter)
        self.g = cp.asarray(np.clip(g, 0, None), dtype=cp.float32)
        self.floor = max(float(self.g.max()) * 1e-6, EPS)
        self.f = cp.clip(cp.asarray(init, dtype=cp.float32), 0, None)
        self._X = cp.repeat(cp.arange(self.nx, dtype=cp.float32), model.n_y * model.K)
        #: Per view: how far it is moved in the sheet and across it (px).
        self.shifts = [(0.0, 0.0)] * model.n_angles
        self.background = cp.zeros_like(self.g) if settings.background else None
        self.light_left = (model.attenuation_factors(self.f, threshold)
                           if model.optics.attenuation > 0 else None)
        self.norms = self._norms()
        self.f += 1e-3 * max(float(self.f.mean()), EPS)
        self._f_prev = self._step_prev = None

    def _add_scattered(self, image):
        """Plus the part that is scattered in the tissue on its way out."""
        if self.scatter_strength > 0:
            from cupyx.scipy.ndimage import gaussian_filter
            image = image + self.scatter_strength * gaussian_filter(
                image, self.scatter_sigma, mode="nearest")
        return image

    def _norms(self):
        """Per subset: how strongly its views see every voxel."""
        m, cp = self.model, self.model.cp
        nx = self.nx if self.light_left is not None else 1  # else all alike
        out = []
        for views in m.subsets:
            total = cp.zeros((nx, m.N, m.N), dtype=cp.float32)
            for k in views:
                ii, jj = m.coords(k, *self.shifts[k])
                if self.light_left is None:
                    m.spread(1, ii, jj, m.W.ravel(), total)
                else:
                    m.spread(nx, cp.tile(ii, nx), cp.tile(jj, nx),
                             (self.light_left[k].astype(cp.float32) * m.W[None]).ravel(), total)
            out.append(total)
        return out

    def _project(self, y, k, dy, dz):
        """Image of ``y`` in view ``k`` and the sample positions used."""
        from cupyx.scipy.ndimage import map_coordinates
        m, cp = self.model, self.model.cp
        ii, jj = m.coords(k, dy, dz)
        I = cp.tile(ii, self.nx); J = cp.tile(jj, self.nx)
        samples = map_coordinates(y, cp.stack([self._X, I, J]), order=1, mode="constant",
                                  cval=0.0).reshape(self.nx, m.n_y, m.K)
        if self.light_left is not None:
            samples = samples * self.light_left[k]
        return self._add_scattered(m.forward(samples)), I, J

    def _extrapolated(self):
        """The estimate, moved on along the last update (Biggs-Andrews)."""
        cp, f = self.model.cp, self.f
        if not self.settings.accelerate or self._f_prev is None:
            return f
        step = f - self._f_prev
        if self._step_prev is not None:
            a = float(cp.sum(step * self._step_prev)
                      / (cp.sum(self._step_prev * self._step_prev) + EPS))
            f = cp.clip(f + min(max(a, 0.0), 0.7) * step, 0, None)
        self._step_prev = step
        return f

    def run_pass(self):
        """One Richardson-Lucy pass over all subsets of the views."""
        m, cp, weight = self.model, self.model.cp, self.settings.smoothing
        gradient = _hessian_gradient if self.settings.regularizer == "hessian" else _tv_gradient
        y = self._extrapolated()
        for views, norm in zip(m.subsets, self.norms):
            num = cp.zeros_like(y)
            for k in views:
                image, I, J = self._project(y, k, *self.shifts[k])
                if self.background is not None:
                    image = image + self.background[:, k, :]
                ratio = self._add_scattered(self.g[:, k, :] / (image + self.floor))
                vals = m.adjoint(ratio)
                if self.light_left is not None:
                    vals = vals * self.light_left[k]
                m.spread(self.nx, I, J, vals.ravel(), num)
            den = norm
            if weight > 0:
                den = den * cp.clip(1.0 + weight * gradient(cp, y), 0.2, None)
            update = cp.where(norm > EPS, num / cp.maximum(den, EPS), 1.0)
            # Bounded steps: where the model predicts ~0 but the data is not,
            # the ratio explodes.
            y = cp.nan_to_num(y * cp.clip(update, 0.0, 5.0), nan=0.0, posinf=0.0)
        self._f_prev, self.f = self.f, y

    def refine(self):
        """Background and positions of the views, from the estimate so far."""
        from cupyx.scipy.ndimage import gaussian_filter
        cp = self.model.cp
        new = list(self.shifts)
        for k in range(self.model.n_angles):
            image, _, _ = self._project(self.f, k, *self.shifts[k])
            target = self.g[:, k, :]
            if self.background is not None:
                # Scattered light: what the model leaves, smoothed.
                self.background[:, k, :] = cp.clip(
                    gaussian_filter(target - image, (2.0, 12.0), mode="nearest"), 0, None)
                target = target - self.background[:, k, :]
            if self.settings.register_views:
                new[k] = self._better_position(k, image, target)
        if self.settings.register_views:
            # A common shift of all views is the axis, not a wobble.
            dy, dz = (float(np.mean([p[a] for p in new])) for a in (0, 1))
            self.shifts = [(p[0] - dy, p[1] - dz) for p in new]
            self.norms = self._norms()
            self._f_prev = self._step_prev = None

    def _better_position(self, k, image, target):
        """One step towards the best fit, from a parabola in each direction."""
        cp, h = self.model.cp, 0.5 * self.model.scale

        def misfit(img):
            return float(cp.sum((img - target) ** 2))

        def misfit_at(dy, dz):
            return misfit(self._project(self.f, k, dy, dz)[0])
        dy, dz = self.shifts[k]
        here = misfit(image)
        steps = []
        for ay, az in ((h, 0.0), (0.0, h)):
            up, down = misfit_at(dy + ay, dz + az), misfit_at(dy - ay, dz - az)
            bend = up - 2 * here + down
            steps.append(float(np.clip(0.5 * h * (down - up) / bend, -h, h)) if bend > 0 else 0.0)
        return dy + steps[0], dz + steps[1]

    def residual(self, rows: slice):
        """Squared misfit in ``rows`` and the data's own square sum."""
        cp = self.model.cp
        misfit = total = 0.0
        for k in range(self.model.n_angles):
            image, _, _ = self._project(self.f, k, *self.shifts[k])
            if self.background is not None:
                image = image + self.background[:, k, :]
            misfit += float(cp.sum((image[rows] - self.g[rows, k, :]) ** 2))
            total += float(cp.sum(self.g[rows, k, :] ** 2))
        return misfit, total


# ---------------------------------------------------------------------------
# The whole volume
# ---------------------------------------------------------------------------

def _refine_after(settings: FusionSettings, every=4) -> set:
    """The passes after which background and positions are refined."""
    if not (settings.register_views or settings.background):
        return set()
    n = int(settings.iterations)
    return {p for p in [1, 3, 5] + list(range(5 + every, n, every)) if p < n - 1}


def fuse_on_gpu(cp, g, angles, offset, sheet_sigma, init, settings: FusionSettings,
                reverse_rotation=False, scatter=(0.0, 0.0), progress_callback=None,
                x_range=None, slab=None, stats=None) -> np.ndarray:
    """See :func:`.fusion.fuse_volume`; ``g`` is ``(n_x, n_angles, n_y)``.

    Every slab of ``slab`` slices (default: what fits) carries a few extra on
    each side for the 3D smoothing, which are dropped afterwards. ``scatter``
    is (strength, sigma px) of the scattered light. With ``x_range`` only
    those slices are fused and returned. ``stats``, a dict, gets "residual",
    the relative squared misfit.
    """
    n_x, _, n_y = g.shape
    N = init.shape[1]
    optics, n_iter = settings.optics, int(settings.iterations)
    model = _ImageModel(cp, angles, n_y, N, offset, sheet_sigma, optics,
                        settings.subsets, reverse_rotation)
    halo = max(4, model.blur_reach)
    if slab is None:
        slab = model.slab_size(halo, settings.background)
    threshold = (0.1 * float(np.percentile(init, 99.5)) if optics.attenuation > 0 else 0.0)
    refine_after = _refine_after(settings)

    out = np.empty((n_x, N, N), dtype=np.float32)
    lo, hi = (0, n_x) if x_range is None else x_range
    starts = list(range(lo, hi, slab))
    misfit = total = 0.0
    for i, x0 in enumerate(starts):
        x1 = min(hi, x0 + slab)
        a0, a1 = max(0, x0 - halo), min(n_x, x1 + halo)
        part = _Slab(model, g[a0:a1], init[a0:a1], settings, scatter, threshold)
        for it in range(n_iter):
            part.run_pass()
            if it in refine_after:
                part.refine()
            if progress_callback:
                progress_callback(i * n_iter + it + 1, len(starts) * n_iter)
        inner = slice(x0 - a0, x1 - a0)
        if stats is not None:
            m, t = part.residual(inner)
            misfit += m
            total += t
        out[x0:x1] = cp.asnumpy(part.f[inner])
        del part
        cp.get_default_memory_pool().free_all_blocks()
    if stats is not None:
        stats["residual"] = misfit / max(total, 1e-30)
    return out[lo:hi]
