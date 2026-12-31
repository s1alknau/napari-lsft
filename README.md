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
5. Press **Start scan**. The light sheet switches on and off by itself.

### Several colours

Switch on two or more laser lines and leave **One image per laser line** ticked.
At every angle the lines light one after the other, with an image each. You get
one stack per colour, and one file each (`scan_488nm.h5`, `scan_532nm.h5`).

- The emission filter stays in place, so it has to be a multi-band one that
  **blocks every laser line you use**. Check 532 nm: many quad-band filters are
  made for 561 nm instead and let 532 nm through to the camera.
- Dyes that glow in the same band and are excited by the same line cannot be told
  apart, e.g. GFP and YFP. Record a sample with only one of them to see how much
  of it shows up in the other colours.
- A Daheng camera can have its own exposure per line, next to the laser power.
- ImSwitch may hand out an image from before the switch: set the settle time
  longer than the exposure.
- The reconstruction panel takes **All colours** of a scan together. The axis is
  found once for all of them, so the volumes fit on top of each other.
- The objective may show one colour slightly shifted or larger. **Colour alignment**
  measures this in every scan and takes it out; the values can also be entered by
  hand. *Along* the capillary it needs structure that both colours show (outline,
  autofluorescence, or a few multi-colour beads next to the sample). A colour that
  shares nothing with the first is measured over a third one that shares structure
  with both. Without that, the value stays 0 and the panel says so.
- Compare colours only at the same angle: use the raw stacks, not the live image,
  which shows the angle the capillary stands at now.

Without hardware: choose *simulated* as camera source and connect only the camera.

## Reconstruct

Open **Plugins → LSFT Reconstruction**.

1. Load a TIFF, HDF5 or Zarr stack, or choose a layer. A new scan is chosen by itself.
2. Check the angles, see [below](#angles).
3. Keep **Auto-detect axis position and tilt** on.
4. Press **Reconstruct**.
5. Change to the tab **View and export** to look at the volume and save it.

The stack must have the axes `(angles, X along the capillary, Y across it)`.

| Setting | Meaning |
|---|---|
| Method | *Direct* takes seconds to minutes. *Multi-view fusion* is sharper but slow |
| Correct wobble | Shifts back sideways movement of the sample |
| Even out frame brightness | Corrects laser drift and bleaching |
| Downsample | Below 1 for a quick preview. The size of the result is shown above **Reconstruct** |
| Output size | Edge length of a slice, *auto* = image width |
| Pre-/Post-filter σ | Smoothing before or after the reconstruction |
| Pixel size | For the fusion: size of an image pixel in the sample. Filled in by itself once the [objective is measured](#pixel-size-of-an-objective) |
| Light sheet | For the fusion: thickness and shape of the sheet in µm. The adapter's values are calculated, not measured |
| Fusion runs on | GPU (needs CuPy and CUDA) or CPU |

### Angles

- **Recorded** is the range that all frames of the stack cover together. Scans of
  this plugin bring it along (also in HDF5 and Zarr files). For other files enter
  what was set in the scan: a wrong range puts every frame at a wrong angle.
- **Use** picks the frames for the reconstruction. Those outside are left out.
  The panel shows how many frames that are.
- Over several turns the angles count on: in a scan from 0 to 720°, 0 to 360 is the
  first turn and 360 to 720 the second. If both are used, views of the same angle are
  averaged: less noise, but blurred if the sample moved in between.

A 360° scan is better than 180°: every plane is seen twice, so axis, tilt and wobble can be found reliably. Below 180° part of the volume stays empty.

### View and export

The tab **Calculate** makes a volume, the tab **View and export** is for finished
ones. It works on the volume named at its top; for another one, select it in
napari's layer list. **Save the volume** writes it as TIFF, HDF5 or Zarr.

A new volume is shown with a contrast that fits it. To change it, type other
values for black and white under **Contrast**; **Auto** brings the fitting ones
back. Only the display changes, not the data.

The capillary's wall and everything outside it are removed from every new volume
by themselves, because noise out there shows in the 3D view. You see the
layer *without capillary*; the original stays in the layer list, hidden. This
needs memory for both.

- To correct the radius, type another value under **Capillary** and press
  **Remove capillary**. **Find** brings the found one back.
- If the plugin finds no wall, or bright parts lie outside it (it may be the edge
  of the sample), it removes nothing and says so. Type the radius then.

For talks, under **Scale bar and video**:

- **Scale bar** shows one in the image. It needs the voxel size, which comes
  with volumes calculated here if the pixel size was known; type it for others.
  While it is on, napari's coordinates are micrometers.
- **Save video...** films a full turn around each ticked axis, one after the
  other, from the view as it is. X is the capillary. The MP4 (Full HD, H.264) can be dragged onto a PowerPoint slide; for
  an endless turn choose *Loop until Stopped* under *Playback*. A GIF works
  too, with fewer pictures and colours.

**Save 3D model...** writes the volume's surface as a GLB file. In PowerPoint
choose *Insert > 3D Models > This Device* and turn it with the mouse. On a slide
show, let it move with the *Turntable* animation or a *Morph* transition.

- The model has a surface only, no inside. **Surface at** sets the brightness it
  follows; **Show surface** shows it in napari first.
- Use the volume without capillary, or the wall hides the sample.

### Pixel size of an objective

Measure it once per objective, in the control panel under **Objective**:

1. Choose the objective in place (**Add...** if it is missing) and connect the camera.
2. Bring a reference of known size into focus, e.g. a stage micrometer. It does
   not glow: light it from behind with light that passes the emission filter, or
   take the filter out.
3. Press **Measure pixel size**, enter the line spacing (stage micrometer: often
   10 µm) and press **Take image and measure**.
4. Check that a blue line lies on every line of the reference, then **Save**.

The lines may fill the image, as a grid does, or only a part of it (then at
least 10 of them). If they are not found or there are none, choose **Any known length** and put the ends of the
blue line on two points of known distance.

After changing the objective, choose it in the list: the plugin cannot see which
one is in place. Every scan remembers the pixel size it was made with, also in
its file, and the reconstruction uses it. Older scans keep theirs.

- A value holds for one objective and one camera. Measure again after changing
  the tube lens or camera adapter.
- Daheng camera: binning is taken into account. ImSwitch does not tell the
  binning: with another image size than when measuring, no value is filled in.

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

## Daheng camera

USB 3 cameras from Daheng (tested against a stand-in for the MER2-630-60U3M, not
yet on the real camera) work without ImSwitch. Install the *Galaxy Windows SDK*
from daheng-imaging.com; nothing has to be installed with pip. In the control
panel choose **Daheng camera (USB 3)** as source: connected cameras are listed,
**Search** looks again. Only one program can use a camera at a time, so close
ImSwitch and Galaxy Viewer first.

Every image is triggered after the capillary has stopped turning. When a scan
starts, the exposure is changed to the nearest whole number of light-sheet sweeps,
also that of each laser line: the sensor reads row by row, and only then does every
row get the same light. The fields show the new values. Start with
4 x 4 binning: the volume needs the image width squared, so a full 3088 x 2064
image would make a volume of about 80 GB.

### Trigger from the galvo

With **Trigger: Galvo (start of a sweep)** the galvo board starts every image of
a scan at the same point of the light-sheet sweep. It needs the current galvo firmware and a cable, see
[firmware/PINOUT.md](firmware/PINOUT.md) under "Camera trigger". Tested in
simulation only.

## Motorised stage and focus

**Stage and focus** in the control panel moves XY and Z in micrometres, stores
positions and finds the focus. ImSwitch is not needed. Tested in simulation
only, not yet on a real stage.

| Drive | What it needs |
|---|---|
| **Zeiss (Micro-Manager)** | A motorised stage or focus, Micro-Manager with a working configuration (`.cfg`; adapter `ZeissCAN29` for an Axio Observer) and `pip install pymmcore` in napari's environment. The device interface version of `pymmcore` has to match Micro-Manager's (*Help > About*). Close ZEN and Micro-Manager first. |
| **UC2 motors** | Step/direction drivers on the X, Y, Z axes of the LSFT board or of a separate UC2 board, and the travel per step. On the LSFT board the axes are off: set them to `AXIS_KIND_STEPDIR` in `firmware/src/config.h` and flash it. |
| **Simulated** | Nothing. With the simulated camera the image moves and blurs too. |

- Before connecting, retract the objective or set **Limits** so that Z cannot
  reach the chamber. The limits are counted from the position at connection;
  moves beyond them are refused.
- Try the first moves with small steps and check direction and distance.
- The stage is locked during a scan.
- **Find focus** needs camera and light. It moves the objective, not the light
  sheet: aim the sheet at the capillary first.

### Test scene

Try stage, focus and scan without hardware: choose **Simulated** as camera
source (Sample: *Test scene*) and as drive, connect both, switch a laser line
on and press **Live**. The scene is 5 x 5 mm, the image shows 0.96 mm of it.

![Map of the test scene](docs/test_scene.png)

- The position readout is the point in the image centre: X + looks further
  right, Y + further up. The crosses carry their coordinates.
- **Positions** lists the objects; **Go to** drives there. Each is sharp at its
  own Z between -20 and 60 µm, so use **Find focus**.
- The capillary turns with the rotation axis. **Go to** *Polyp*, find the focus
  and start a scan to get a volume of it. The targets beside it do not turn.

## Development

How the code is laid out, how to add a camera or a card, and how to run the
tests: [docs/developers.md](docs/developers.md).

## License

BSD-3-Clause
