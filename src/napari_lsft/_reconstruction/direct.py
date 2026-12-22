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

    A full turn sees every point twice, at (theta, r) and (theta + 180, -r);
    both are averaged. A half turn sees it once; the far side of each frame
    supplies the other half of the plane. The angle axis is closed across the
    seam (360 back to 0, or 180 onto the mirrored first frame) so no gap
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
    span = step * n_angles
    two_pi = 2 * np.pi

    def lookup(sino, theta, r):
        idx = ((theta - angles[0]) % two_pi) / step
        pts = np.array([idx.ravel(), (r + mid_y).ravel()])
        return map_coordinates(sino, pts, order=interpolation_order,
                               mode="constant", cval=0.0).reshape(theta.shape)

    if span > 1.5 * np.pi:
        # Full turn: close the angle axis (row n == row 0) and average the two
        # views of every point.
        sino = sinogram
        if abs(span - two_pi) < 0.5 * step:
            sino = np.vstack([sinogram, sinogram[:1]])
        recon = 0.5 * (lookup(sino, theta_grid, r_grid)
                       + lookup(sino, theta_grid + np.pi, -r_grid))
    else:
        # Half turn: theta beyond 180 is the same line seen from the other
        # side. The row at exactly 180 is the first frame mirrored about the
        # axis; append it so the seam interpolates instead of dropping to 0.
        sino = sinogram
        if abs(span - np.pi) < 0.5 * step:
            y = np.arange(n_y)
            mirrored = np.interp(2 * mid_y - y, y, sinogram[0], left=0, right=0)
            sino = np.vstack([sinogram, mirrored[None, :]])
        rel = (theta_grid - angles[0]) % two_pi
        upper = rel >= np.pi
        theta_l = np.where(upper, theta_grid - np.pi, theta_grid)
        r_l = np.where(upper, -r_grid, r_grid)
        recon = lookup(sino, theta_l, r_l)

    recon[r_grid > r_max] = 0.0
    return recon
