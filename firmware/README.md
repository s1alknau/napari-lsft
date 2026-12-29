# LSFT firmware (ESP32)

This firmware switches the **lasers** and turns the **capillary**. It speaks the UC2-REST protocol, so the napari plugin, ImSwitch and [`acquire_lsft.py`](../acquisition/acquire_lsft.py) work with it directly.

The **light sheet** is driven by a second board, the UC2 galvo board, with its own firmware in [`galvo/`](galvo/).

## Install in the browser

This is the quickest way. It needs Chrome or Edge and a USB cable, nothing else.

| Board | Function | Installer |
|---|---|---|
| ESP32 NodeMCU | Lasers and capillary rotation | [**Install the ESP32 firmware**](https://s1alknau.github.io/Nematostella-time-series/installer.html?board=lsft) |
| UC2 galvo board (XIAO ESP32-S3) | Light sheet sweep | [**Install the galvo firmware**](https://s1alknau.github.io/Nematostella-time-series/installer.html?board=lsft-galvo) |

1. Close napari and ImSwitch. Only one program can use the port.
2. **Galvo board: switch ±24 V off first.** Leave it off until the board has restarted.
3. Open the installer from the table. The board is already selected.
4. Click **Connect & Install** and choose the port.

On this rig's galvo board the browser method works only sometimes. If it stops at "Failed to initialize", hold BOOT, press RESET and try again, or use the [esptool command](galvo/README.md#build-and-flash).

## Hardware

| Part | This rig |
|---|---|
| Controller | ESP32-WROOM-32 NodeMCU (38 pin) on an OSOYOO breakout |
| Rotation | 28BYJ-48 (5 V) on a ULN2003 driver |
| Lasers | 4 lines, PWM into the laser drivers |

Pins are listed in [PINOUT.md](PINOUT.md) and set in [`src/config.h`](src/config.h).

- **Feed the ULN2003 from 5 V**, not 3.3 V, best from its own supply. Connect the grounds.
- **Lasers need drivers.** The pins only carry a 3.3 V control signal.
- If you move pins, avoid GPIO 0, 1, 2, 3, 5, 6–11, 12 and 15. GPIO 34–39 are inputs only.

## Build and flash

Only needed if you change the code. Close napari and ImSwitch, then flash with [PlatformIO](https://platformio.org/):

```bash
cd firmware
pio run -t upload
```

## Test

```bash
python firmware/tools/lsft_selftest.py --port COM4
```

The test needs only `pyserial`. It checks the board, one laser and the motor, and prints PASS or FAIL for each. Wear goggles, or add `--skip-laser`.

For wiring checks without a PC there is a stand-alone sketch in [`test_laser_stepper/`](test_laser_stepper/). It replaces the firmware, so flash this one again afterwards. Tools for the galvo board are in [`tools/galvo/`](tools/galvo/).

## Calibrating the rotation

**A wrong step count blurs every reconstruction.** The motor has nominally 4096 half-steps per turn. The real gearbox gives about 4076, which is an error of 0.9° over half a turn.

1. Mark the capillary.
2. Command exactly 10 turns (10 × 360°).
3. Measure how many degrees the mark went too far.
4. New value = old value × 3600 ÷ (3600 + degrees too far). Use a negative number if it stopped short.
5. Enter it and repeat:

| Program | Setting |
|---|---|
| napari plugin | `STEPS_PER_TURN` in [`_devices/lsft_board.py`](../src/napari_lsft/_devices/lsft_board.py) |
| `acquire_lsft.py` | `--units-per-rev` |
| ImSwitch | `"stepsPerTurn"` of the rotator |

If the motor loses steps, lower `maxSpeed` in `config.h` from 900 to 300–500. The coils switch off 1.5 s after a move (`holdMs`), the gearbox holds the position.

## Using ImSwitch

- Only one program can own the board. If the plugin drives it, start ImSwitch with the camera-only setup [`LSFT_camera.json`](../acquisition/LSFT_camera.json).
- For rotation from ImSwitch, the positioner's `axes` must contain `"A"`, see the [acquisition guide](../acquisition/README.md).

## Protocol

One JSON object per line at 115200 baud. Replies stand between `++` and `--`.

```
> {"task":"/motor_act","qid":7,"motor":{"steppers":[{"stepperid":0,"position":1024,"speed":400,"isabs":0}]}}
< ++
< {"qid":7,"return":1}
< --
```

| Endpoint | Function |
|---|---|
| `/state_get`, `/state_act` | Identity (`LSFT-ESP32`), restart |
| `/laser_act` | `LASERid` 1–4, `LASERval` 0–255 |
| `/laser_set` | Move a laser channel to another pin |
| `/motor_act`, `/motor_get`, `/motor_set` | Move, stop, read or set the position. Axis 0 is the capillary |
| `/home_act` | Homing, only for axes with an endstop |
| `/dac_act`, `/ledarr_act` | Accepted but without effect on this rig |

For developers: a reply must never contain the word `error`, because UC2-REST then aborts the command. Refusals are `{"return":0}`, see [`src/protocol.h`](src/protocol.h).

## Sheet sweep from the ESP32 (fallback)

With `GALVO_ENABLED 1` in `config.h` the ESP32 can produce the sweep itself through `/dac_act` on GPIO 25 and 26.

- The capillary motor uses the same pins and must be moved first.
- The output is 0–3.3 V at a few mA. It needs an op-amp stage and the galvo driver. **Never connect a mirror coil directly.**
- Start with a small amplitude, or limit it with `GALVO_MAX_AMPLITUDE`.

## Problems

See [Troubleshooting](../TROUBLESHOOTING.md).
