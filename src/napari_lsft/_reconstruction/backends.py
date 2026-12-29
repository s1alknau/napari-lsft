"""What the fusion runs on: the GPU (CuPy) or the CPU (NumPy, SciPy).

``fusion_core`` is written once, against ``xp``: an object that offers all of
NumPy's (or CuPy's) functions plus the few things that differ, listed in
:class:`_Backend`. So both give the same result, but for rounding.
"""

import concurrent.futures
import os
import sys

import numpy as np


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


class _Backend:
    """An array library (all its functions, by their usual names) plus:

    - ``gaussian_filter(array, sigma, mode)``
    - ``asnumpy(array)``
    - ``free_memory()`` in bytes, ``release_memory()``
    - ``sampler(N, ii, jj)``: the points ``(ii, jj)`` of N x N slices.
      ``read(slices)`` gives ``(nx, N, N)`` -> ``(nx, points)``, bilinear and
      0 beyond the outermost pixels' centres; ``spread(values, out)`` is its
      exact adjoint: ``(nx, points)`` is added to the slices ``out``. A pixel
      that is spread to but never read grows without end in the fusion.
    """

    def __init__(self, library):
        self._library = library

    def __getattr__(self, name):
        return getattr(self._library, name)


class GpuBackend(_Backend):
    def __init__(self, cp):
        super().__init__(cp)
        from cupyx.scipy.ndimage import gaussian_filter
        self.gaussian_filter = gaussian_filter

    def free_memory(self) -> int:
        return self.cuda.Device().mem_info[0]

    def release_memory(self):
        self.get_default_memory_pool().free_all_blocks()

    def sampler(self, N, ii, jj):
        return _GpuSampler(self._library, N, ii, jj)


class _GpuSampler:
    def __init__(self, cp, N, ii, jj):
        self.cp, self.N, self.ii, self.jj = cp, N, ii, jj
        self._nx = None

    def _for_slices(self, nx):
        """The points, repeated for every slice."""
        if nx != self._nx:
            cp = self.cp
            self._nx = nx
            self._I, self._J = cp.tile(self.ii, nx), cp.tile(self.jj, nx)
            self._X = cp.repeat(cp.arange(nx, dtype=cp.int64), self.ii.size)
        return self._X, self._I, self._J

    def read(self, slices):
        from cupyx.scipy.ndimage import map_coordinates
        cp, nx = self.cp, len(slices)
        X, I, J = self._for_slices(nx)
        return map_coordinates(slices, cp.stack([X.astype(cp.float32), I, J]), order=1,
                               mode="constant", cval=0.0).reshape(nx, -1)

    def spread(self, values, out):
        import cupyx
        cp, N = self.cp, self.N
        X, I, J = self._for_slices(len(out))
        flat, vals = out.ravel(), values.ravel()
        i0 = cp.floor(I).astype(cp.int64); j0 = cp.floor(J).astype(cp.int64)
        fi = I - i0; fj = J - j0
        read = (I >= 0) & (I <= N - 1) & (J >= 0) & (J <= N - 1)
        for di, dj, ww in ((0, 0, (1 - fi) * (1 - fj)), (1, 0, fi * (1 - fj)),
                           (0, 1, (1 - fi) * fj), (1, 1, fi * fj)):
            a = i0 + di; b = j0 + dj
            ok = read & (a < N) & (b < N)
            cupyx.scatter_add(flat, (X * N * N + a * N + b)[ok], (vals * ww)[ok].astype(cp.float32))


class CpuBackend(_Backend):
    """NumPy, with the slices shared out over ``n_workers`` threads."""

    def __init__(self, n_workers=4):
        super().__init__(np)
        from scipy.ndimage import gaussian_filter
        self.gaussian_filter = gaussian_filter
        self.n_workers = max(1, int(n_workers))
        self._threads = concurrent.futures.ThreadPoolExecutor(self.n_workers)

    def asnumpy(self, array):
        return np.asarray(array)

    def free_memory(self) -> int:
        import psutil
        return psutil.virtual_memory().available

    def release_memory(self):
        pass

    def sampler(self, N, ii, jj):
        return _CpuSampler(self, N, ii, jj)

    def for_parts(self, n, work):
        """``work(slice)`` for ``n`` slices in parts, all at the same time."""
        edges = np.linspace(0, n, min(n, self.n_workers) + 1).astype(int)
        list(self._threads.map(work, [slice(a, b) for a, b in zip(edges[:-1], edges[1:])]))


class _CpuSampler:
    """The bilinear weights as a sparse matrix (points x pixels), the same
    for every slice."""

    def __init__(self, backend, N, ii, jj):
        self.backend, self.N, self.ii, self.jj = backend, N, ii, jj
        self._weights = None

    @property
    def _matrix(self):
        if self._weights is None:
            from scipy.sparse import csr_array
            N, n = self.N, self.ii.size
            i0 = np.floor(self.ii).astype(np.int32); j0 = np.floor(self.jj).astype(np.int32)
            fi = self.ii - i0; fj = self.jj - j0
            a = np.stack([i0, i0 + 1, i0, i0 + 1], axis=1)
            b = np.stack([j0, j0, j0 + 1, j0 + 1], axis=1)
            w = np.stack([(1 - fi) * (1 - fj), fi * (1 - fj), (1 - fi) * fj, fi * fj], axis=1)
            read = ((self.ii >= 0) & (self.ii <= N - 1)
                    & (self.jj >= 0) & (self.jj <= N - 1))
            ok = read[:, None] & (a < N) & (b < N)
            rows = np.concatenate([[0], np.cumsum(ok.sum(axis=1))]).astype(np.int32)
            self._weights = csr_array(
                (w[ok].astype(np.float32), (a * N + b)[ok], rows), shape=(n, N * N))
        return self._weights

    def read(self, slices):
        nx = len(slices)
        matrix = self._matrix
        out = np.empty((nx, matrix.shape[0]), dtype=np.float32)

        def work(part):
            out[part] = (matrix @ slices[part].reshape(-1, self.N ** 2).T).T
        self.backend.for_parts(nx, work)
        return out

    def spread(self, values, out):
        matrix = self._matrix.T

        def work(part):
            out[part] += (matrix @ values[part].T).T.reshape(-1, self.N, self.N)
        self.backend.for_parts(len(out), work)
