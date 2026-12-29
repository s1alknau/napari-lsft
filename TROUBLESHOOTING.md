# Troubleshooting

Find the symptom, try the fixes from top to bottom, and **change one thing at a time**.

> **Switch the ±24 V off at once** if a mirror hums or buzzes continuously, sits at its end stop, or a galvo gets hot (limit 45 °C).

## First checks

1. **12 V on the UC2 galvo board?** Without it the board still answers over USB, but the mirrors do not move.
2. **Are both COM ports there?** This lists them. Normally COM4 is the LSFT board and COM7 the galvo board.

    ```bash
    python -m serial.tools.list_ports
    ```

3. **Is another program using the port or the camera?** Close ImSwitch, serial monitors and Galaxy Viewer.
4. **Hardware or software?** Without connecting any board, choose *simulated* as camera source and connect. If a scan runs there, the software is fine.

## Connection

| Symptom or message | Likely cause | Fix |
|---|---|---|
| `uc2rest is not installed` / `pyserial is not installed` | Package missing in napari's environment | `pip install UC2-REST pyserial requests` there |
| `Could not open COM…` | Port in use, or wrong number | Close the other program, check the port list |
| No COM port at all | USB plug loose, often after moving cables, or USB hub without power | ±24 V off, check the hub, plug USB in again. A [hub with locking plugs](hardware/galvo-box/README.md#optional-accessory-usb-hub) helps |
| `MOCK - no board answered` or `Wrong Firmware` | Wrong port, or the board has no LSFT firmware | Set the right port; [flash the firmware](firmware/README.md#install-in-the-browser) |
| ESP32 opens on another port than requested | UC2-REST found a different board first | Enter the port explicitly |
| `… did not identify as a UC2 galvo scanner` | The two ports are swapped | Galvo port = the XIAO board (COM7) |
| `Galvo firmware … reports DAC mapping …` | Galvo firmware does not match the plugin | Flash [`firmware/galvo`](firmware/galvo/). Do not bypass this check, it protects the scanners |
| Web installer: `Failed to initialize` on the galvo board | The installer's flash helper runs only sometimes on this board | Use the BOOT button and try again, or flash with [esptool `--no-stub`](firmware/galvo/README.md#build-and-flash) |

## Laser and light sheet

| Symptom | Likely cause | Fix |
|---|---|---|
| No laser light | Line off, value 0, or driver without power | Switch the line on, raise the value slowly, check the laser driver |
| Mirrors do not move, board answers | 12 V missing on the UC2 board (about 150 mV at the signal headers) | Connect 12 V |
| | ±24 V missing, or signal plug not seated | Check supply and plugs with the power off |
| Only one mirror moves | Cable or plug of the other chain | Swap **one** part at a time with the working chain |
| Mirror runs to the end stop | One supply rail missing, or a signal wire on GND | ±24 V off. Check +24 V, GND, −24 V and the [signal pins](firmware/PINOUT.md#galvo-sig-headers) |
| Continuous hum | Servo oscillates | ±24 V off, check plugs and wiring |
| Galvo or driver hot | Mirror held away from rest, or oscillating | ±24 V off. Lukewarm drivers are normal, warm galvos are not |
| Sweep mirrored | `+` and `−` swapped | Harmless. Swap the two wires if it matters |
| Sheet stands upright instead of flat | Wrong mirror sweeps | Direction: *Horizontal - X mirror (lower)* |
| `Galvo did not acknowledge` | Board busy or restarted | Try again, then reconnect |
| Stripes or flicker in the image | Too few sweeps per exposure | Raise **Sweep rate** or the exposure time |
| Sweep rate cannot be raised | Speed limit protects the scanner | Shorter sheet, or shape *Triangle* |
| Ends of the sheet brighter | Sine sweep lingers there | Shape *Rounded triangle* |
| "Light sheet ON" does nothing with only the ESP32 connected | The sheet is driven by the UC2 board | Connect the galvo board |

## Beam and alignment

| Symptom | Likely cause | Fix |
|---|---|---|
| Spot cut off on one side | Beam not centred on mirror 1 | [Step 8](hardware/lsft-adapter/README.md#step-8--centre-the-beam-on-mirror-1) |
| Beam too high or too low at the capillary | Height of the galvo block | Washers, [step 9](hardware/lsft-adapter/README.md#step-9--check-height-and-direction) |
| Beam widens right behind the collimator | Collimator too close to the fibre | [Step 7](hardware/lsft-adapter/README.md#step-7--collimate-the-beam) |
| Focus never reaches the capillary | Aligned in air | Fill the chamber: water moves the focus by about 3 mm |
| Focus blurred everywhere | Lens reversed, or glass dirty | Focus lens: curved side to the galvo. Collimator: flat side to the fibre |
| Sheet gets darker at the ends | Sweep longer than the lens passes | Stay below ±3° (about 5 mm) |
| Alignment lost after tightening | Screws tightened unevenly | Tighten in turns, check again |
| Hood does not close, or light escapes at the cables | Old hood `haube_s6` (slots too narrow, roof too low), or no foam in the slots | Print `haube_s7`, [step 13](hardware/lsft-adapter/README.md#step-13--fit-the-hood) |

## Chamber and capillary

| Symptom | Likely cause | Fix |
|---|---|---|
| Water at the capillary | O-ring dry, cut or missing; groove rough | Take the seal holder out, check the ring, smooth the groove, grease |
| Water at the bottom glass | Slot not sealed | Dry it, seal with silicone grease |
| Water through the wall | Porous print | Coat the inside; print with ≥ 4 walls and 100 % infill |
| Capillary does not turn, motor does | M2 clamp loose | Push the capillary 6 mm in, tighten the clamp |
| Capillary turns stiffly | O-rings dry or bushes tight | Grease, ream the bushes by hand |
| Sample wobbles | Capillary bent or play in the bushes | Straight capillary, correct bush; **Correct wobble** in the reconstruction |

## Rotation

| Symptom | Likely cause | Fix |
|---|---|---|
| Motor buzzes, does not turn | Coil order wrong | Swap IN2 and IN3 (`pin[1]`, `pin[2]` in `config.h`) |
| Loses steps | Too fast, or driver on 3.3 V | 5 V for the ULN2003, lower `maxSpeed` (300–500) |
| ESP32 restarts when the motor starts | Supply breaks down | Separate 5 V supply for the driver, common GND |
| 360° is not a full turn | Steps per turn not calibrated | [Calibrate the rotation](firmware/README.md#calibrating-the-rotation) |

## Camera and acquisition

| Symptom or message | Likely cause | Fix |
|---|---|---|
| `Camera connect failed` | Camera in use, or its software missing | Close other programs. ImSwitch source: start ImSwitch with its HTTP server. Daheng source: install the Galaxy SDK |
| `Connect both the ESP32 and the camera first` | One of them is not connected | Connect both |
| `No laser line is on` | The stack would be dark | Switch a line on in **Illumination** |
| `Auto light sheet is on but no galvo board is connected` | Galvo board missing | Connect it, or untick **Auto light sheet during scan** |
| Images blurred by movement | Capillary still settling | Raise **Settle (s)** |
| Signal fades during the scan | Bleaching | Less laser power, fewer angles; **Even out frame brightness** |

## Reconstruction

| Symptom | Likely cause | Fix |
|---|---|---|
| Rings, double edges or blurred volume | Rotation axis wrong | **Auto-detect axis position and tilt**. It works best with a 360° scan |
| Sheared, or does not close | Angle range or steps per turn wrong | Under **Recorded** enter the angles of the scan, all turns together; calibrate the rotation |
| Mirrored volume | Direction of rotation reversed | **Reverse rotation direction** |
| Volume swapped or squeezed | Image axes swapped | The stack must be `(angles, X along the capillary, Y)` |
| Very slow, or memory full | Volume too large | **Downsample** 0.5 or less, or binning in the camera |
| Only CPU offered | No CUDA GPU, or CuPy missing | Install CuPy, or use *Direct (fast)* |
| Grainy with fusion | Too many passes, too little smoothing | About 15 passes, smoothing 0.004–0.01 |
| One side darker | Attenuation set for the wrong side | Toggle **Sheet enters from the right** or **Camera on the other side** |

## Still stuck?

Run the self-test for the LSFT board with napari closed. It checks laser and motor without the plugin:

```bash
python firmware/tools/lsft_selftest.py --port COM4
```

Then open an [issue on GitHub](https://github.com/s1alknau/napari-lsft/issues) with the symptom, the exact message and the self-test output.
