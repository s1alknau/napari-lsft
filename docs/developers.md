# For developers

## Where to find what

Everything is in `src/napari_lsft`.

| Folder / file | What is in it |
|---|---|
| `_control_widget.py`, `_widget.py` | the two napari panels: they only put the cards together |
| `_panels/` | the cards, one file each, plus the common look (`style.py`, `tooltips.py`) |
| `_devices/` | boards, cameras, stage, simulation. No Qt |
| `_reconstruction/` | the calculation: axis, corrections, direct method, fusion. No Qt, no devices |
| `_acquire.py` | the scan loop: turn, wait, take an image |
| `_pixel_size.py` | finds the evenly spaced lines of a reference object. No Qt |
| `_reader.py`, `_writer.py` | file formats |

```mermaid
graph TD
    W["_control_widget.py, _widget.py"] --> P["_panels/"]
    P --> A["_acquire.py"]
    P --> D["_devices/"]
    P --> R["_reconstruction/"]
    P --> F["_writer.py"]
    A --> F
```

Arrows mean "uses". Nothing points back up, so the lower parts also work in
scripts and tests without napari.

## How the cards work together

The control panel holds the connected devices: `panel.controller` (LSFT board),
`panel.galvo`, `panel.source` (camera); `None` = not connected. Every card gets
the panel and reaches the others through it, e.g. `panel.camera.stop_live()`.

In the reconstruction panel each card turns its controls into settings
(`axis.params()`, `method.fusion()`, `output.params()`), and the panel hands
them to `reconstruct_colours`. For several colours it first finds what they share:
axis and wobble (`volume.py`), the shift of each colour on the camera
(`colours.py`) and, for the fusion, the position of every view, in one more run
on the sum of all colours. Then it calls `reconstruct_volume` for each.

These cards are on the tab *Calculate*. Those on *View and export* only get the
viewer and work on the volume that `volume_layer()` (`recon_save.py`) names.

## How to add ...

- **a camera**: a `FrameSource` in `_devices/camera.py`, a line in
  `make_frame_source`, an entry in the source list of `_panels/camera.py`. Set
  `binning` if the camera knows it and `camera_id` if there can be several: the
  measured pixel sizes are kept per camera. Set `exposes_on_request` if every
  frame is exposed after it was asked for, or scans in several colours wait longer.
- **a stage**: a `Stage` in `_devices/stage.py`, an entry in the drive list of
  `_panels/stage.py`.
- **a laser line**: `LASER_LINES` in `_panels/lasers.py`, and its
  colour in `COLORMAPS` (`_panels/recon_data.py`).
- **a fusion setting**: a field in `_reconstruction/settings.py`, its effect in
  `fusion_core.py`, a control in `_panels/recon_method.py`.
- **a light sheet** (other lenses): a line in `SHEETS` in
  `_panels/recon_method.py`.
- **a card**: a `QGroupBox` in its own file under `_panels/`, one line in the
  panel (in the reconstruction panel: under the tab it belongs to).

## Tests

```
pip install pytest
pytest tests
```

They need no hardware and open no window: the simulated rig stands in for
camera, board and stage. The GPU tests are skipped without a CUDA GPU.

After a change to the calculation, compare the result with the one before: the
tests check that a known sample is found again, not that every number is
the same.

## Beware

- The DAC limits exist twice, in `_devices/galvo.py` and in the galvo firmware
  (`firmware/galvo/src`). Change both.
- `firmware/tools/galvo` uses `_devices/galvo.py`.
- `fusion_core.py` runs on GPU and CPU. Use `xp` instead of `numpy` or `cupy`
  there; what the two do differently goes into `backends.py`.
- After some GPU errors CUDA refuses all further work in the same process. The
  panel therefore runs the fusion in a process of its own
  (`_reconstruction/own_process.py`) and starts it once more after a crash. Do
  not calculate on the GPU in napari's process. In scripts:
  `reconstruct_volume(..., own_process=True)`.
- Closing a port switches nothing off. Lasers and mirrors must be told first,
  see `disconnect_lsft` and `disconnect_galvo` in `_panels/boards.py`.
