"""
The fusion itself, with the full image model, for GPU and CPU alike.

``xp`` is what it runs on (see ``backends``).

- :class:`_ImageModel` turns samples of the sheet into camera rows and back:
  geometry, sheet shape and objective blur. The same for the whole volume.
- :class:`_Slab` holds a few slices with everything that belongs to them:
  data, estimate, attenuation, background and the views' positions. The
  volume is worked through slab by slab so it fits a small graphics card.
- :func:`fuse_slabs` cuts the volume into slabs and puts it back together.
"""

import numpy as np

from .settings import FusionSettings, Optics

EPS = 1e-9

#: Every update of a voxel is held back by this share of the weight that a
#: subset of the views gives a voxel on average. Far from the axis the sheets of
#: one subset lie further apart than they are thick: some voxels are seen only
#: by a sheet's faint edge, and undamped those grew without end. In simulation
#: 0.5 was better than 0.2 for thin and thick sheets, and lost no fine detail.
DAMPING = 0.5


# ---------------------------------------------------------------------------
# Smoothing
# ---------------------------------------------------------------------------

def _tv_gradient(xp, u, mean):
    """d/du of the total variation (of u scaled to mean 1)."""
    u = u / (mean + EPS)
    gx = xp.diff(u, axis=0, append=u[-1:]); gy = xp.diff(u, axis=1, append=u[:, -1:])
    gz = xp.diff(u, axis=2, append=u[:, :, -1:])
    m = xp.sqrt(gx * gx + gy * gy + gz * gz + 1e-6)
    px, py, pz = gx / m, gy / m, gz / m
    return -(xp.diff(px, axis=0, prepend=xp.zeros_like(px[:1]))
             + xp.diff(py, axis=1, prepend=xp.zeros_like(py[:, :1]))
             + xp.diff(pz, axis=2, prepend=xp.zeros_like(pz[:, :, :1])))


def _hessian_gradient(xp, u, mean):
    """d/du of sum |Hessian| (Frobenius), u scaled to mean 1."""
    u = u / (mean + EPS)
    R = xp.roll
    pairs = ((0, 1), (0, 2), (1, 2))
    d2 = [R(u, -1, a) - 2 * u + R(u, 1, a) for a in range(3)]
    mx = [R(R(u, -1, a), -1, b) - R(u, -1, a) - R(u, -1, b) + u for a, b in pairs]
    m = xp.sqrt(sum(h * h for h in d2) + 2 * sum(h * h for h in mx) + 1e-6)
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

    def __init__(self, xp, angles, n_y, N, offset, sheet_sigma, optics: Optics,
                 n_subsets, reverse_rotation):
        self.xp, self.n_y, self.N, self.optics = xp, n_y, N, optics
        self.n_angles = len(angles)
        self.scale = n_y / N
        self.centre = (N - 1) / 2.0
        z_sign = 1.0 if reverse_rotation else -1.0
        self.r = np.arange(n_y) - (n_y / 2.0 + offset)
        #: The circle in a slice that the detector covered at every angle.
        at = (np.arange(N) - self.centre) * self.scale
        radius = max(1.0, min(-self.r[0], self.r[-1]))
        self.covered = xp.asarray(np.hypot(at[:, None], at[None, :]) <= radius)
        #: Per view: direction along the detector row, and across the sheet.
        self.dirs = [((np.cos(th), z_sign * np.sin(th)), (-z_sign * np.sin(th), np.cos(th)))
                     for th in angles]
        n_sub = max(1, min(int(n_subsets), self.n_angles))
        self.subsets = [list(range(q, self.n_angles, n_sub)) for q in range(n_sub)]
        self._sheet(sheet_sigma)
        self._objective()
        self._r_xp = xp.asarray(self.r, dtype=xp.float32)[:, None]
        self._s_xp = xp.asarray(self.s, dtype=xp.float32)[None, :]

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
        self.W = self.xp.asarray(W, dtype=self.xp.float32)      # (n_y, K)

    def _objective(self):
        """Detection blur per sheet sample: in focus, plus defocus (a disc of
        radius NA/n * |s|, sigma ~ radius / 2). Samples with nearly the same
        blur are grouped, so each group is one filter per view."""
        xp, o = self.xp, self.optics
        self.blur_groups, self.blur_reach = None, 0
        if o.det_blur_px > 0 or o.det_na > 0:
            sig_s = np.sqrt(o.det_blur_px ** 2 + (o.det_na / 1.33 * np.abs(self.s) / 2.0) ** 2)
            key = np.round(sig_s / 0.25) * 0.25
            self.blur_groups = [(float(v), xp.asarray(np.nonzero(key == v)[0]))
                                for v in np.unique(key)]
            self.blur_reach = int(np.ceil(3 * sig_s.max())) + 2

    def sampler(self, k, dy=0.0, dz=0.0):
        """Reads and spreads view ``k``'s samples in the slices, the view
        moved by ``dy`` in the sheet and ``dz`` across it."""
        d, nv = self.dirs[k]
        r, s = self._r_xp + dy, self._s_xp + dz
        ii = (r * d[0] + s * nv[0]) / self.scale + self.centre
        jj = (r * d[1] + s * nv[1]) / self.scale + self.centre
        return self.xp.sampler(self.N, ii.ravel(), jj.ravel())

    def forward(self, samples):
        """(nx, n_y, K) sheet samples -> (nx, n_y) image."""
        W = self.W[None]
        if self.blur_groups is None:
            return (samples * W).sum(axis=2)
        return sum(_blur(self.xp, (samples[:, :, idx] * W[:, :, idx]).sum(axis=2), sigma)
                   for sigma, idx in self.blur_groups)

    def adjoint(self, image):
        """(nx, n_y) image -> (nx, n_y, K) sheet sample weights."""
        W = self.W[None]
        if self.blur_groups is None:
            return image[:, :, None] * W
        out = self.xp.empty(image.shape + (self.K,), dtype=self.xp.float32)
        for sigma, idx in self.blur_groups:
            out[:, :, idx] = _blur(self.xp, image, sigma)[:, :, None] * W[:, :, idx]
        return out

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
        xp, o, n_y, T = self.xp, self.optics, self.n_y, self._depth
        nx, scale, mid = f.shape[0], self.scale, (T - 1) // 2
        depth = (np.arange(T) - mid) * scale
        at_samples = xp.asarray(np.round(self.s / scale).astype(np.int64) + mid)
        tissue = (xp.gaussian_filter(f, 1.5) > threshold).astype(xp.float32) * float(o.attenuation)
        out = []
        for d, nv in self.dirs:
            gi, gj = ((self.r[:, None] * d[a] + depth[None, :] * nv[a]) / scale + self.centre
                      for a in (0, 1))
            m = xp.sampler(self.N, xp.asarray(gi.ravel(), dtype=xp.float32),
                           xp.asarray(gj.ravel(), dtype=xp.float32)
                           ).read(tissue).reshape(nx, n_y, T)
            if o.sheet_from_high:
                way_in = xp.cumsum(m[:, ::-1], axis=1)[:, ::-1]
            else:
                way_in = xp.cumsum(m, axis=1)
            if o.camera_flip:
                way_out = xp.cumsum(m, axis=2) * scale
            else:
                way_out = xp.cumsum(m[:, :, ::-1], axis=2)[:, :, ::-1] * scale
            path = way_in + way_out - m * (0.5 + 0.5 * scale)
            out.append(xp.exp(-path[:, :, at_samples]).astype(xp.float16))
            del m, way_in, way_out, path
        return out

    # ---- memory ----
    def slab_size(self, halo, background) -> int:
        """As many slices per slab as fit: ~24 volume-sized temporaries per
        slice (update, smoothing), the sample coordinates of one angle and,
        with attenuation, its factors for every angle, the normalisation per
        subset and the full rotated grid of one angle."""
        free = self.xp.free_memory()
        N, samples = self.N, self.n_y * self.K
        per_slice = 24 * N * N * 4 + 16 * samples * 4
        if self.optics.attenuation > 0:
            per_slice += (samples * self.n_angles * 2 + len(self.subsets) * N * N * 4
                          + 6 * self.n_y * self._depth * 4)
        if background:
            per_slice += self.n_angles * self.n_y * 4
        return int(max(4, min(64, 0.8 * free / per_slice - 2 * halo)))


def _blur(xp, image, sigma):
    """Blur that mirrors the image at its border: the sample goes on beyond
    it, so as much light comes in as goes out. It must keep a flat image flat
    and be its own adjoint, which the normalisation (``_Slab._norms``) relies
    on: with "constant" the outermost rows went black pass by pass."""
    return xp.gaussian_filter(image, sigma, mode="reflect") if sigma > 0 else image


# ---------------------------------------------------------------------------
# One slab
# ---------------------------------------------------------------------------

class _Slab:
    """A few slices: their data ``g`` (nx, n_angles, n_y), the estimate ``f``
    and what is refined on the way."""

    def __init__(self, model: _ImageModel, g, init, settings: FusionSettings,
                 scatter, threshold, shifts=None):
        xp = model.xp
        self.model, self.settings, self.nx = model, settings, g.shape[0]
        self.scatter_strength, self.scatter_sigma = (float(v) for v in scatter)
        self.g = xp.asarray(np.clip(g, 0, None), dtype=xp.float32)
        self.floor = max(float(self.g.max()) * 1e-6, EPS)
        self.f = xp.clip(xp.asarray(init, dtype=xp.float32), 0, None)
        #: Per view: how far it is moved in the sheet and across it (px).
        self.shifts = shifts or [(0.0, 0.0)] * model.n_angles
        self.background = xp.zeros_like(self.g) if settings.background else None
        self.light_left = (model.attenuation_factors(self.f, threshold)
                           if model.optics.attenuation > 0 else None)
        self.norms = self._norms()
        self.f += 1e-3 * max(float(self.f.mean()), EPS)
        #: Limit for what is outside the circle.
        self.brightest = float((self.f * model.covered).max())
        self._f_prev = self._step_prev = None

    def _mean(self, f) -> float:
        """Mean inside the circle; what is outside must not set the scale."""
        inside = self.model.covered
        return float((f * inside).sum() / (self.nx * inside.sum()))

    def _add_scattered(self, image):
        """Plus the part that is scattered in the tissue on its way out."""
        if self.scatter_strength > 0:
            image = image + self.scatter_strength * self.model.xp.gaussian_filter(
                image, self.scatter_sigma, mode="nearest")
        return image

    def _norms(self):
        """Per subset: how strongly its views see every voxel."""
        m, xp = self.model, self.model.xp
        nx = self.nx if self.light_left is not None else 1  # else all alike
        out = []
        for views in m.subsets:
            total = xp.zeros((nx, m.N, m.N), dtype=xp.float32)
            for k in views:
                seen = m.W[None]
                if self.light_left is not None:
                    seen = self.light_left[k].astype(xp.float32) * seen
                m.sampler(k, *self.shifts[k]).spread(seen.reshape(nx, -1), total)
            out.append(total)
        #: Weight of "leave it as it is" in every update, see DAMPING.
        self.steady = DAMPING * sum(
            float((n * m.covered).sum()) for n in out) / (len(out) * nx * float(m.covered.sum()))
        return out

    def _project(self, y, k, dy, dz):
        """Image of ``y`` in view ``k``, and the view's sampler."""
        m = self.model
        sampler = m.sampler(k, dy, dz)
        samples = sampler.read(y).reshape(self.nx, m.n_y, m.K)
        if self.light_left is not None:
            samples = samples * self.light_left[k]
        return self._add_scattered(m.forward(samples)), sampler

    def _extrapolated(self):
        """The estimate, moved on along the last update (Biggs-Andrews)."""
        xp, f = self.model.xp, self.f
        if not self.settings.accelerate or self._f_prev is None:
            return f
        step = f - self._f_prev
        if self._step_prev is not None:
            a = float(xp.sum(step * self._step_prev)
                      / (xp.sum(self._step_prev * self._step_prev) + EPS))
            f = xp.clip(f + min(max(a, 0.0), 0.7) * step, 0, None)
        self._step_prev = step
        return f

    def run_pass(self):
        """One Richardson-Lucy pass over all subsets of the views."""
        m, xp, weight = self.model, self.model.xp, self.settings.smoothing
        gradient = _hessian_gradient if self.settings.regularizer == "hessian" else _tv_gradient
        y = self._extrapolated()
        for views, norm in zip(m.subsets, self.norms):
            num = xp.zeros_like(y)
            for k in views:
                image, sampler = self._project(y, k, *self.shifts[k])
                if self.background is not None:
                    image = image + self.background[:, k, :]
                ratio = self._add_scattered(self.g[:, k, :] / (image + self.floor))
                vals = m.adjoint(ratio)
                if self.light_left is not None:
                    vals = vals * self.light_left[k]
                sampler.spread(vals.reshape(self.nx, -1), num)
            den = norm
            if weight > 0:
                den = den * xp.clip(1.0 + weight * gradient(xp, y, self._mean(y)), 0.2, None)
            # Where these views hardly see a voxel their word counts little.
            update = (num + self.steady) / (den + self.steady + EPS)
            # Bounded steps: where the model predicts ~0 but the data is not,
            # the ratio explodes.
            y = xp.nan_to_num(y * xp.clip(update, 0.0, 5.0), nan=0.0, posinf=0.0)
            # Outside the circle a voxel is seen by few views, some only by
            # the sheet's faint edge: nothing holds it back there.
            y = xp.where(m.covered, y, xp.minimum(y, self.brightest))
        self._f_prev, self.f = self.f, y

    def refine(self):
        """Background and positions of the views, from the estimate so far."""
        xp = self.model.xp
        new = list(self.shifts)
        for k in range(self.model.n_angles):
            image, _ = self._project(self.f, k, *self.shifts[k])
            target = self.g[:, k, :]
            if self.background is not None:
                # Scattered light: what the model leaves, smoothed.
                self.background[:, k, :] = xp.clip(
                    xp.gaussian_filter(target - image, (2.0, 12.0), mode="nearest"), 0, None)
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
        xp, h = self.model.xp, 0.5 * self.model.scale

        def misfit(img):
            return float(xp.sum((img - target) ** 2))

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
        xp = self.model.xp
        misfit = total = 0.0
        for k in range(self.model.n_angles):
            image, _ = self._project(self.f, k, *self.shifts[k])
            if self.background is not None:
                image = image + self.background[:, k, :]
            misfit += float(xp.sum((image[rows] - self.g[rows, k, :]) ** 2))
            total += float(xp.sum(self.g[rows, k, :] ** 2))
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


def _shifts_at(row, known):
    """The views' known positions (``FusionSettings.view_shifts``) at a row."""
    if known is None:
        return None
    rows, shifts = known
    i = np.interp(row, rows, np.arange(len(rows)))
    lo, part = int(i), i - int(i)
    here = shifts[lo] if part == 0 else (1 - part) * shifts[lo] + part * shifts[lo + 1]
    return [(float(dy), float(dz)) for dy, dz in here]


def fuse_slabs(xp, g, angles, offset, sheet_sigma, init, settings: FusionSettings,
               reverse_rotation=False, scatter=(0.0, 0.0), progress_callback=None,
               x_range=None, slab=None, stats=None) -> np.ndarray:
    """See :func:`.fusion.fuse_volume`; ``g`` is ``(n_x, n_angles, n_y)``.

    Every slab of ``slab`` slices (default: what fits) carries a few extra on
    each side for the 3D smoothing, which are dropped afterwards. ``scatter``
    is (strength, sigma px) of the scattered light. With ``x_range`` only
    those slices are fused and returned. ``stats``, a dict, gets "residual",
    the relative squared misfit, and "view_shifts", the views' positions.
    """
    n_x, _, n_y = g.shape
    N = init.shape[1]
    optics, n_iter = settings.optics, int(settings.iterations)
    model = _ImageModel(xp, angles, n_y, N, offset, sheet_sigma, optics,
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
    rows, shifts = [], []
    for i, x0 in enumerate(starts):
        x1 = min(hi, x0 + slab)
        a0, a1 = max(0, x0 - halo), min(n_x, x1 + halo)
        part = _Slab(model, g[a0:a1], init[a0:a1], settings, scatter, threshold,
                     _shifts_at((x0 + x1 - 1) / 2.0, settings.view_shifts))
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
            rows.append((x0 + x1 - 1) / 2.0)
            shifts.append(part.shifts)
        out[x0:x1] = xp.asnumpy(part.f[inner])
        del part
        xp.release_memory()
    if stats is not None:
        stats["residual"] = misfit / max(total, 1e-30)
        stats["view_shifts"] = np.array(rows), np.array(shifts)
    return out[lo:hi]
