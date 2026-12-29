"""Direct reconstruction: every frame is an infinitely thin section."""

import numpy as np
from scipy.ndimage import map_coordinates


def reconstruct_slice(
    sinogram: np.ndarray,
    angles: np.ndarray,
    output_size: int,
    center_offset: float = 0.0,
    interpolation_order: int = 3,
    reverse_rotation: bool = False,
) -> np.ndarray:
    """
    Reconstruct one YZ cross-section from its polar sampling.

    Parameters
    ----------
    sinogram : np.ndarray
        2D array of shape (n_angles, n_y_lab). Each row is the detector
        readout at one rotation angle.
    angles : np.ndarray
        Rotation angles in radians, shape (n_angles,), evenly spaced.
    output_size : int
        Size of the output square image (output_size x output_size).
    center_offset : float
        Axis position relative to the detector midpoint (pixels).
    interpolation_order : int
        Spline interpolation order (1=linear, 3=cubic).
    reverse_rotation : bool
        The stage turns the other way than positive angles assume; without
        this the cross-section comes out mirrored.

    Every half turn sees each point once, at (theta, r), (theta + 180, -r),
    (theta + 360, r) and so on. All views there are get averaged, however far
    the scan went; what no frame saw stays 0. The angle axis is closed across
    the seam (360 back to 0, or 180 onto the mirrored first frame) so no gap
    opens there.
    """
    n_angles, n_y = sinogram.shape
    mid_y = n_y / 2.0 + center_offset
    # Radius the detector actually covers on both sides of the axis.
    r_max = max(1.0, min(mid_y, n_y - 1 - mid_y))

    # Fixed pixel scale, centred on the axis: the output spans n_y detector
    # pixels whatever the axis offset, so every slice of a volume has the
    # same scale (an off-centre or tilted axis used to magnify some slices
    # more than others). Points the detector did not cover come out as 0.
    coords = (np.arange(output_size) - (output_size - 1) / 2.0) * (n_y / output_size)
    ys_grid, zs_grid = np.meshgrid(coords, coords, indexing="ij")
    r_grid = np.sqrt(ys_grid ** 2 + zs_grid ** 2)
    # Positive angles turn the sample as SimulatedRig does (scipy's rotate
    # in the (Y, Z) plane); checked by reconstructing its phantom.
    z_sign = 1.0 if reverse_rotation else -1.0
    theta_grid = np.arctan2(z_sign * zs_grid, ys_grid) % (2 * np.pi)

    step = (angles[-1] - angles[0]) / (n_angles - 1) if n_angles > 1 else np.pi
    span = abs(step) * n_angles
    seen = np.arange(n_angles) * abs(step)  # how far the scan was at each frame
    turn = 1.0 if step >= 0 else -1.0

    # After whole half turns comes the first frame again, mirrored about the
    # axis if their number is odd.
    halves = round(span / np.pi)
    sino, end = sinogram, halves * np.pi
    if halves and abs(span - end) < abs(step) and end - seen[-1] > 1e-6 * abs(step):
        again = sinogram[0]
        if halves % 2:
            y = np.arange(n_y)
            again = np.interp(2 * mid_y - y, y, again, left=0, right=0)
        sino = np.vstack([sinogram, again[None, :]])
        seen = np.append(seen, end)

    total, views = np.zeros((2, output_size, output_size))
    rows = np.arange(len(seen))
    # First seen within the first half turn, on this side of the axis or the other.
    since = (turn * (theta_grid - angles[0])) % (2 * np.pi)
    side = np.where(since >= np.pi, -1.0, 1.0)
    since = since % np.pi
    for _ in range(int(np.ceil(seen[-1] / np.pi)) + 1):
        there = since <= seen[-1] + 1e-9
        if not there.any():
            break
        at = np.array([np.interp(since[there], seen, rows),
                       (side * r_grid)[there] + mid_y])
        total[there] += map_coordinates(sino, at, order=interpolation_order,
                                        mode="constant", cval=0.0)
        views += there
        since, side = since + np.pi, -side
    recon = total / np.maximum(views, 1)

    recon[r_grid > r_max] = 0.0
    return recon
