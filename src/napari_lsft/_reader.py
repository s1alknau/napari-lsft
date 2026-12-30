"""
Reader module for rotational light-sheet data.

Supports TIFF stacks, HDF5 files, and Zarr arrays.
Expected data shape: (n_angles, height, width) where
  - axis 0 = rotation angles
  - axis 1 = X (along capillary / light-sheet scan)
  - axis 2 = Y_lab (detector pixels perpendicular to capillary)
"""

from pathlib import Path
from typing import Callable, List, Optional, Union

import dask.array as da
import h5py
import numpy as np
import tifffile
import zarr


def napari_get_reader(
    path: Union[str, List[str]],
) -> Optional[Callable]:
    """Return reader function if path is a supported format."""
    if isinstance(path, list):
        path = path[0]
    path = Path(path)

    if path.suffix.lower() in (".tif", ".tiff"):
        return read_tiff
    elif path.suffix.lower() in (".h5", ".hdf5"):
        return read_hdf5
    elif path.is_dir() and (path / ".zarray").exists():
        return read_zarr
    elif path.suffix.lower() == ".zarr":
        return read_zarr
    return None


def read_tiff(path: Union[str, List[str]]):
    """Read a TIFF stack as (n_angles, height, width).

    Some acquisition TIFFs store one frame per page but carry series metadata
    that collapses to a single frame (e.g. ``series.shape == (1, H, W)`` with
    many pages), which would otherwise load as a single-angle stack. When the
    page count does not match the first axis we stack the pages explicitly
    (lazily, via dask) so large multi-GB rotational stacks load correctly and
    without reading everything into RAM at once.
    """
    if isinstance(path, list):
        path = path[0]
    path = str(path)

    with tifffile.TiffFile(path) as tif:
        n_pages = len(tif.pages)
        page_shape = tif.pages[0].shape
        page_dtype = tif.pages[0].dtype
        single = tif.asarray() if n_pages == 1 else None

    if n_pages > 1:
        data = _lazy_tiff_page_stack(path, n_pages, page_shape, page_dtype)
    else:
        data = single

    meta = {
        "name": Path(path).stem,
        "metadata": {"source": path, "format": "tiff"},
    }
    return [(data, meta, "image")]


def _lazy_tiff_page_stack(path, n_pages, shape, dtype):
    """Return a lazy (n_pages, H, W) dask array, one TIFF page per angle.

    Each page is read independently via ``tifffile.imread(path, key=i)`` (a
    fresh open per page) so reads are correct under lazy/parallel execution and
    bypass any misdetected series shape. Falls back to an eager keyed read if
    dask is unavailable.
    """
    try:
        import dask
        import dask.array as da

        arrays = [
            da.from_delayed(dask.delayed(tifffile.imread)(path, key=i),
                            shape=shape, dtype=dtype)
            for i in range(n_pages)
        ]
        return da.stack(arrays, axis=0)
    except Exception:
        return tifffile.imread(path, key=range(n_pages))


def _about_scan(attrs) -> dict:
    """What a scan of this plugin has stored with its frames."""
    out = {key: str(attrs[key]) for key in ("objective", "light_sheet", "laser", "scan") if key in attrs}
    out.update({key: float(attrs[key]) for key in ("pixel_um", "angle_start", "angle_step")
                if key in attrs})
    return out


def read_hdf5(path: Union[str, List[str]]):
    """Read HDF5 file. Uses the first 3D dataset found or 'data' key."""
    if isinstance(path, list):
        path = path[0]
    path = str(path)

    with h5py.File(path, "r") as f:
        # Try common dataset names first. Guard isinstance(Dataset): a key
        # with one of these names may be a Group (no ndim) -> skip it and
        # fall back to the recursive search below.
        for key in ("data", "images", "projections", "stack"):
            if key in f and isinstance(f[key], h5py.Dataset) and f[key].ndim >= 3:
                data, about = f[key][:], _about_scan(f[key].attrs)
                break
        else:
            # Find first 3D dataset
            data, about = None, {}
            def _find_3d(name, obj):
                nonlocal data, about
                if isinstance(obj, h5py.Dataset) and obj.ndim >= 3 and data is None:
                    data, about = obj[:], _about_scan(obj.attrs)
            f.visititems(_find_3d)

        if data is None:
            raise ValueError(f"No 3D dataset found in {path}")

    meta = {
        "name": Path(path).stem,
        "metadata": {"source": path, "format": "hdf5", **about},
    }
    return [(data, meta, "image")]


def _is_zarr_array(obj) -> bool:
    """Duck-typed check for a zarr array (works on both zarr v2 and v3).

    Avoids ``isinstance(obj, zarr.hierarchy.Group)``, which breaks on
    zarr v3 where the ``zarr.hierarchy`` module was removed. A zarr array
    exposes ``shape``/``ndim``; a group does not.
    """
    return hasattr(obj, "shape") and hasattr(obj, "ndim")


def _find_3d_zarr_array(z):
    """Return the first 3D array in a zarr array-or-group, or None."""
    if _is_zarr_array(z):
        return z if z.ndim >= 3 else None

    # Treat as a group: prefer common dataset names, then scan members.
    candidates = list(("data", "images", "projections", "stack"))
    try:
        candidates += [k for k in z.keys() if k not in candidates]
    except AttributeError:
        candidates += [k for k in z if k not in candidates]

    for key in candidates:
        try:
            member = z[key]
        except KeyError:
            continue
        if _is_zarr_array(member) and member.ndim >= 3:
            return member
    return None


def read_zarr(path: Union[str, List[str]]):
    """Read Zarr array as dask array for lazy loading."""
    if isinstance(path, list):
        path = path[0]
    path = str(path)

    z = zarr.open(path, mode="r")
    arr = _find_3d_zarr_array(z)
    if arr is None:
        raise ValueError(f"No 3D dataset found in {path}")

    data = da.from_zarr(arr)

    meta = {
        "name": Path(path).stem,
        "metadata": {"source": path, "format": "zarr", **_about_scan(arr.attrs)},
    }
    return [(data, meta, "image")]


def load_data_array(
    path: str, dataset_key: Optional[str] = None
) -> np.ndarray:
    """
    Utility to load data from any supported format into a numpy array.

    Parameters
    ----------
    path : str
        Path to data file.
    dataset_key : str, optional
        HDF5/Zarr dataset key. If None, auto-detect.

    Returns
    -------
    np.ndarray
        Data array of shape (n_angles, n_x, n_y_lab).
    """
    path = Path(path)

    if path.suffix.lower() in (".tif", ".tiff"):
        return tifffile.imread(str(path)).astype(np.float32)

    elif path.suffix.lower() in (".h5", ".hdf5"):
        with h5py.File(str(path), "r") as f:
            if dataset_key and dataset_key in f:
                return f[dataset_key][:].astype(np.float32)
            result = read_hdf5(str(path))
            return result[0][0].astype(np.float32)

    elif path.suffix.lower() == ".zarr" or path.is_dir():
        result = read_zarr(str(path))
        data = result[0][0]
        if isinstance(data, da.Array):
            data = data.compute()
        return data.astype(np.float32)

    raise ValueError(f"Unsupported format: {path.suffix}")
