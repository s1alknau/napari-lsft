# napari-lsft

**Light Sheet Fluorescence Tomography** — a napari plugin that runs the LSFT rig and turns a rotation scan into a 3D volume.

![Rotational light-sheet tomography principle](examples/lsft_nema_hd_anim.gif)

*A thin light sheet sections the sample (here a* Nematostella vectensis *phantom) while the capillary turns. Every angle adds one slice, and the slices are combined into the volume.*

## What you need

| | |
|---|---|
| Parts to buy, with prices | [Purchased components](hardware/COMPONENTS.md) |
| Light path | [LSFT adapter: assembly and alignment](hardware/lsft-adapter/README.md) |
| Electronics | [Galvo box: assembly](hardware/galvo-box/README.md) |
| Wiring | [Pin and connector reference](firmware/PINOUT.md) |
| Firmware | [ESP32 firmware](firmware/README.md) |
| Something does not work | [Troubleshooting](TROUBLESHOOTING.md) |

To reconstruct existing data you only need the plugin.

## Installation

```bash
pip install git+https://github.com/s1alknau/napari-lsft.git
```

To run the rig as well:

```bash
pip install "napari-lsft[control] @ git+https://github.com/s1alknau/napari-lsft.git"
```

For development, clone the repository and run `pip install -e .` in it.

## Record a scan

Open **Plugins → LSFT Control & Acquisition**. Follow the [power-up sequence](firmware/PINOUT.md#power-up-and-power-down) and wear goggles.

1. Connect the ESP32 (COM4), the galvo board (COM7) and the camera.
2. Switch on a laser line at low power.
3. Set the sheet length and press **Light sheet ON**. Check the image.
4. Set the number of angles. The default is 360 images over 360°.
5. Press **Acquire**. The light sheet switches on and off by itself.

Without hardware: choose *simulated* as camera source and connect only the camera.

## Reconstruct

Open **Plugins → LSFT Reconstruction**.

1. Load a TIFF, HDF5 or Zarr stack, or choose a layer.
2. Enter the angles of the scan.
3. Keep **Auto-detect axis position and tilt** on.
4. Press **Reconstruct**, then save as TIFF, HDF5 or Zarr.

The stack must have the axes `(angles, X along the capillary, Y across it)`.

| Setting | Meaning |
|---|---|
| Method | *Direct* takes seconds to minutes. *Multi-view fusion* is sharper but slow |
| Correct wobble | Shifts back sideways movement of the sample |
| Even out frame brightness | Corrects laser drift and bleaching |
| Downsample | Below 1 for a quick preview |
| Output size | Edge length of a slice, *auto* = image width |
| Pre-/Post-filter σ | Smoothing before or after the reconstruction |
| Fusion runs on | GPU (needs CuPy and CUDA) or CPU |

A 360° scan is better than 180°: every plane is seen twice, so axis, tilt and wobble can be found reliably.

## Geometry

- The **capillary** lies along X and is the rotation axis.
- The **light sheet** lies in the XY plane and is thin in Z.
- The **camera** looks along Z.

```
        Z (camera)
        ↑
        |   ═══════════════════  light sheet (XY)
        |         capillary        → X (rotation axis)
        └──────────────────────→ Y
```

The light sheet delivers a real optical section, not a projection. A pixel at position `y` and angle `θ` shows the sample point

```
y_sample = y · cos(θ)
z_sample = y · sin(θ)
```

The reconstruction therefore maps polar to Cartesian coordinates. An inverse Radon transform, as in classical OPT, is not needed.

## License

BSD-3-Clause
