# Pin and connector reference

The wiring of the rig as it is today. How the values were measured, and the old red driver board, are in the [measurement log](MEASUREMENT_LOG.md).

> **Never wire or unplug anything with the ±24 V on.**

## LSFT board (ESP32-WROOM-32, COM4)

Defined in [`src/config.h`](src/config.h).

| GPIO | Function |
|---|---|
| 16 | Laser 1, 488 nm |
| 17 | Laser 2, 532 nm |
| 18 | Laser 3, 632 nm |
| 19 | Laser 4, 405 nm |
| 26 / 25 / 33 / 32 | ULN2003 IN1 / IN2 / IN3 / IN4 (capillary motor) |

The laser pins carry a 3.3 V, 20 kHz PWM signal for laser **drivers**, not for bare diodes.

## UC2 galvo board (XIAO ESP32-S3, COM7)

| Connector | Carries |
|---|---|
| `12V+CAN` | 12 V in, ±5 % |
| `GALVO SIG` `J1005` (`L`) | Signal for the lower mirror, DAC A |
| `GALVO SIG` `J1006` (`R`) | Signal for the upper mirror, DAC B |
| `GALVO PWR` | ±12 V. **Not used. Never connect it to the ±24 V drivers** |

| Internal signal | GPIO |
|---|---|
| DAC MCP4822: SCK / MOSI / CS / LDAC | 7 / 9 / 8 / 6 |
| Trigger outputs: pixel / line / frame | 2 / 3 / 4 |
| Laser gate | 43 |

### GALVO SIG headers

**Pin 1 is the end nearest the XIAO module**, on both headers.

| Pin | Function |
|---|---|
| 1 | GND |
| 2 (middle) | `+` |
| 3 | `−` |

- **Do not trust the print on `J1005`:** it shows `+` and `−` swapped. `J1006` is printed correctly.
- `+` and `−` swapped is harmless, the mirror only moves the other way.
- **A signal wire on GND can destroy the output.** Check with a meter before you connect a driver.
- Measure between `+` and `−`. Against GND you only see half the voltage.

## Galvo drivers (40K-HT set)

| Driver input | Connect to |
|---|---|
| Power, middle | `G` of the supply (black) |
| Power, side marked `+` | `V1`, +24 V (red) |
| Power, other side | `V2`, −24 V (yellow) |
| Signal `+` / `−` / `G` | `+` / `−` / GND of `GALVO SIG` |

The pin order differs between board and driver, so the signal cable is **not** straight-through. Both supply rails are needed: with one missing, the mirror runs to its end stop.

### Which mirror is which

| | Mirror | Mark on the rig | Header | Beam moves |
|---|---|---|---|---|
| **DAC A (X)** | lower, mirror 1 | red, `A` | `J1005` | horizontally, makes the flat sheet |
| **DAC B (Y)** | upper, mirror 2 | blue | `J1006` | vertically |

### Bipolar output

| DAC code | Output |
|---|---|
| 786 | +5 V |
| 2034 | 0 V, mirror at rest |
| 3282 | −5 V |

1 V is about 2° of mirror rotation, or 1.7 mm in the sample (nominal). The firmware never writes a code outside 786…3282, and the plugin refuses a board that reports another mapping.

### Scanning: the point count sets the rate

The plugin uses the light-sheet sweep (`/sheet_act`), whose rate is set directly in Hz. In the older raster scan each point takes about 0.5 ms, so a larger `STEP` makes it faster, not a shorter dwell time.

| Sweep shape | Light along the sheet | Highest rate at 1.7 mm |
|---|---|---|
| Triangle | even | 512 Hz |
| Rounded triangle (default) | even over the central 79 % | 456 Hz |
| Sine | ends brighter | 326 Hz |

## Camera trigger

Not yet run on the rig. The board gives one pulse on its frame output (GPIO 4, 3.3 V) at the start of a sweep, once per requested image. Wiring to a Daheng MER2-U3 camera (8-pin I/O connector), with everything unpowered:

| Galvo board, SMA "Frame" | Camera |
|---|---|
| shield, connect first | pin 2, GPIO GND |
| centre | pin 5, Line2 (high from 1.9 V) |

Not to Line0 (pin 1): that input needs at least 5 V. The camera's "-L" versions have no trigger input.

## Power-up and power-down

**On**

1. 12 V on the UC2 board.
2. Connect the galvo board in the plugin. The mirrors are set to rest.
3. Check that the signal plugs are seated, then switch the ±24 V on. Keep a hand on the switch.
4. One click, then silence. If it hums, switch off.
5. After 15 s, check that galvos and drivers are not hot.

**Off**

1. **±24 V first.**
2. Then disconnect in the plugin and switch the 12 V off.

Keep the ±24 V off whenever nobody is working at the rig. The output during the first moments after switching on the 12 V has not been measured yet.

## Limits

| | |
|---|---|
| Galvo temperature | switch off above 45 °C |
| Coil current | 700 mA average |
| Driver signal input | ±5 V between `+` and `−` |
| Driver supply | ±24 V |
| Sweep speed | about 1 V/ms, enforced by the firmware |
| Capillary motor | 900 half-steps/s |
