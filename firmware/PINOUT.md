# Pin and connector reference — LSFT rig

Everything that was established by measurement on this rig, in one place.
Where a value was measured rather than read from a datasheet, it says so.

---

## 1. LSFT board — ESP32-WROOM-32, COM4

Source of truth is [`src/config.h`](src/config.h); this table only mirrors it.

### Lasers (LEDC PWM, 20 kHz, `LASERid` is 1-based)

| GPIO | LASERid | Wavelength |
|---|---|---|
| 16 | 1 | 488 nm |
| 17 | 2 | 532 nm |
| 18 | 3 | 632 nm |
| 19 | 4 | 405 nm |

The wavelength column is the rig's own labelling, held in `LASER_LINES` in
[`_control_widget.py`](../src/napari_lsft/_control_widget.py) — the firmware
only knows channel numbers.

### A axis — capillary rotation (28BYJ-48 + ULN2003)

| GPIO | ULN2003 |
|---|---|
| 26 | IN1 |
| 25 | IN2 |
| 33 | IN3 |
| 32 | IN4 |

4096 half-steps per turn nominal (gearbox 63.68395:1, ~4076 real). Max about
900 half-steps/s; the firmware clamps whatever UC2-REST asks for.

GPIO25/26 are the ESP32's two DAC pins, so `GALVO_ENABLED` cannot coexist with
this axis — which is fine, the sheet sweep lives on the UC2 board.

X/Y/Z are `AXIS_KIND_OFF`: no translation stage on this rig.

---

## 2. UC2 galvo board — Seeed XIAO ESP32-S3, COM7

### SPI to the MCP4822

| Signal | GPIO | XIAO pad |
|---|---|---|
| SCK | 7 | D9 |
| SDI (MOSI) | 9 | D8 |
| CS | 8 | D10 |
| LDAC | 6 | D7 |

Command nibbles: `0x3` = DAC A ("X"), `0xB` = DAC B ("Y"), both gain 1x,
output active. Bus at 2 MHz. Triggers: pixel D1/GPIO2, line D2/GPIO3,
frame D3/GPIO4; laser gate GPIO43.

**Y is the fast axis** — the firmware's own comment reads *"BEWARE: Y is
pixelclock"*. X indexes lines.

### Connectors

| Connector | Carries |
|---|---|
| `12V+CAN` | 12 V in, ±5 %. **Direct from the PSU — no buck converter.** |
| `GALVO PWR` | ±12 V + GND out to the driver, 2 A max |
| `GALVO SIG` | 3-pin: two outer = differential pair, middle = GND |

The −12 V rail is made on-board by a TPS5430 inverter, measured present and
correct.

**The signal output is unipolar, not ±10 V.** Measured at the driver's input,
five codes across the range fit a straight line to within 46 mV:

    V = 8.147 V − 2.0027 mV × code

So 0 V sits at **code 4068**, full deflection (+5 V) at **code 1571**, and
voltage *falls* as the code rises. Code 2048 — the obvious "middle" — puts
4 V on the scanner, 80 % of full deflection: that is what held the mirror
against its stop and cooked the driver for weeks. The constants live in
`napari_lsft/_galvo.py`; re-measure with `tools/galvo_test.py` if the board is
ever swapped.

**Open question:** with only one scanner, only one of DAC A / DAC B is wired.
Which one has never been established. `firmware/galvo_test/` settles it — hold
`v x 3`, then `v y 3`, and see which one reaches the driver's signal input.

---

## 3. Galvo driver board (red, TDA2030AL, ±15 V nominal)

Runs on the ±12 V from `GALVO PWR`: under-excited but functional.

```
        ┌──────────────────────────────────────┐
        │   [Elkos]        [TDA2030 + Winkel]  │
 −15V ──┤                                      │
  GND ──┤ ◄── GALVO PWR                        ├── +15V  ┐
 +15V ──┤                                      ├── GND   │ "Output"
        │                                      ├── −15V  ┘  UNUSED
    + ──┤                                      ├──┐
    G ──┤ ◄── GALVO SIG                        ├──┤ 7-pin
    − ──┤                                      ├──┤ to the galvo
        │        [blue trimmers]               ├──┘
        └──────────────────────────────────────┘
```

**The two power connectors run in opposite order** — left `−15V, GND, +15V`
top to bottom, right `+15V, GND, −15V`. The right one is the daisy-chain to a
second driver in an X-Y set and stays free here. Feeding it would reverse the
supply.

### 7-pin connector to the galvo

Numbered as on this rig: **pin 1 is the bottom one**, marked with a green dot.
Established by measurement, not from a datasheet — the PT-A40 manual's order
does not apply to this board.

| Pin | Function | Evidence |
|---|---|---|
| 1 | detector line | kΩ to GND |
| 2 | detector line | kΩ to GND |
| 3 | ground | ~0 Ω to GND |
| 4 | ground | ~0 Ω to GND |
| 5 | detector line | kΩ to GND |
| **6** | **MOT+** | 0.14 Ω to TDA2030 pin 4 (output), kΩ to GND |
| **7** | **MOT−** | on ground — single-ended drive |

MOT+ against MOT− reads ~0 Ω one way and kΩ the other: that is the output
stage's body diode to the rail, **not** a short.

### TDA2030AL (TO-220-5, label facing you, legs down, 1 on the left)

| Pin | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| | +IN | −IN | −Vs | **OUT** | +Vs |

Measured healthy: 4↔3 and 4↔5 each conduct one way and block the other.

---

## 4. Galvo — HT-X24439 on a `REV-A3.` adapter board

Numbered the same way: **pin 1 at the bottom**, at the `REV-A3.` silkscreen.
The board carries no function labels; this is all measured.

| Pin | Function | Evidence |
|---|---|---|
| 1 | AGC (detector LED) | invisible in Ω mode — an LED needs ~1.2 V to conduct |
| 2 | photodiode | high but finite against pin 3 |
| 3 | detector common | 0.25 Ω to pin 5 |
| 4 | photodiode | high but finite against pin 3 |
| 5 | ground | 0.25 Ω to pin 3 |
| **6** | **coil** | 1.13 Ω against pin 7 — healthy, no shorted turn |
| **7** | **coil** | |

---

## 5. Galvo ↔ driver wiring — straight 1:1

| Galvo | → | Driver |
|---|---|---|
| 1 | → | 1 |
| 2 | → | 2 |
| 3 | → | 3 |
| 4 | → | 4 |
| 5 | → | 5 |
| 6 | → | 6 (MOT+) |
| 7 | → | 7 (MOT−) |

Confirmed on the bench: wired this way the servo closes its loop and both the
galvo and the driver stay cold. A wrong wiring is unmistakable — the mirror
runs to an end stop and the coil heats within seconds.

A crossing of pins 4 and 5 was tried on the strength of Ω-mode readings that
put driver pins 3 and 4 on ground. Those readings were one-polarity diode
paths, not grounds — the same artefact that made MOT+ against MOT− look like a
short. **Ω-mode readings against ground on this board mean nothing unless
taken in both polarities.**

### If it ever has to be rewired

Coil polarity cannot be measured: the winding is symmetric and the `REV-A3.`
board carries no labels. It is found by trying, and the test takes two seconds:

| | |
|---|---|
| mirror centres and stays cold | correct |
| mirror at an end stop, coil heats | swap **one** pair, 6/7 or 2/4 — never both |

Two possible signs, one attempt. A sweep running in the wrong direction is a
separate matter and is fixed at the signal input (`+` against `−`), not at the
coil.

### Cabling

The original shielded cable was replaced with individual jumper wires. The
manual is explicit that this is not good enough long term:

> *"High speed galvanometers demand for special cables, which are shielded and
> separated between motor and position detector."* — 50 cm recommended,
> 100 cm maximum. The jumpers here are 20 cm, so length is fine; twist the two
> motor wires together and keep them away from the five detector wires.

## 6. Limits

| | |
|---|---|
| Coil current | 700 mA average max (manual) |
| Galvo temperature | switch off above 45 °C (manual) |
| Scanner signal input | ±5 V differential, 200 kΩ — enforced in software by `SCANNER_INPUT_V` |
| Driver supply | ±15 V nominal, running on ±12 V here |
| Heatsink | the driver's black bracket must stay on — it is the TDA2030's heatsink |
