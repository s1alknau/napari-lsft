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
| `GALVO SIG` | 3-pin, two of them — see below. One per DAC. |

The −12 V rail is made on-board by a TPS5430 inverter, measured present and
correct.

### The two `GALVO SIG` headers

Both carry the same arrangement. Measured with one DAC held at +2 V and the
other at 0 V, driver disconnected. **Pin 1 is the outer pin nearest the board
edge**, then 2 and 3 inwards.

| Pin | Function | Reads, at a commanded +2 V |
|---|---|---|
| **1** | **GND** | 0 V |
| **2** | **`+`** | +1 V |
| **3** | **`−`** | −1 V |

All three pairs were read on both headers and agree on one solution; there is
no second reading of the numbers.

**GND is an outer pin, not the middle one.** An earlier version of this file
claimed the opposite. Wired that way, an op-amp output lands on the driver's
reference.

The legs sit symmetrically about ground, so each one against GND shows half
the commanded swing. Only 2 against 3 gives the full 2 V — which is why a
single-ended reading looks like lost gain.

Getting `+` and `−` the wrong way round is **harmless**: the mirror deflects
to the other side of centre, same current, same limits. Confusing either leg
with GND is not.

**The signal output is unipolar, not ±10 V.** Measured at the driver's input,
five codes across the range fit a straight line to within 46 mV:

    V = 8.147 V − 2.0027 mV × code

So 0 V sits at **code 4068**, full deflection (+5 V) at **code 1571**, and
voltage *falls* as the code rises. Code 2048 — the obvious "middle" — puts
4 V on the scanner, 80 % of full deflection: that is what held the mirror
against its stop and cooked the driver for weeks. The constants live in
`napari_lsft/_galvo.py`; re-measure with `tools/galvo_test.py` if the board is
ever swapped.

**Open question:** which header belongs to DAC A and which to DAC B. Both are
alive — each answered with the full 2 V while its DAC was driven — but they
were read one after the other, so that alone does not pair them up. Settle it
by holding one axis at 2 V and the other at 0, then reading pin 2 against
pin 3 on *both* headers in that one state: only one may answer.

    galvoctl.py --axis X hold 2v     # then --axis Y, and compare

This matters with two scanners fitted: swapped, the slow axis runs at sheet
frequency.

---

## 3. HT-40K two-axis set — the current drivers

Two drivers, two scanners, one dual-rail supply. Replaces the red TDA2030AL
board in section 4, which is kept only as a record of the old rig.

### Supply

A dual-output switcher. Its terminal strip reads, left to right:

    L  N  ⏚ │ V2   G  G  G   V1

Each driver takes **three wires** from it — red to `V1`, black to `G`, yellow
to `V2` — and both drivers hang directly on the supply. Nothing is
daisy-chained. Measured at a driver's own power input: **GND in the middle,
−24 V on one side, +24 V on the side marked `+`.**

A true dual rail is not optional. Without the negative one the servo cannot
hold centre, runs to an end stop and draws current — the failure that cost
the first red driver.

**`GALVO PWR` on the UC2 board is out of the picture.** It supplies ±12 V at
2 A and must never feed these.

### Signal

Straight from the UC2 board's `GALVO SIG` headers, `+` to `+`, `−` to `−`,
GND to `G`. The pin *order* differs between the two boards, so the cable is
not a straight-through: GND is an outer pin on the UC2 side.

### Verified, 2026-11-02

Both chains were run at 0.5 V — about 10 % deflection — toggling against 0 V
for a minute each, then both together in opposite phase.

| | |
|---|---|
| Each axis moves **one** mirror, the other stays still | channels are independent |
| DAC A and DAC B each drive their own scanner | established optically, not by meter |
| Galvos **cold** after a minute | the acceptance criterion |
| Drivers lukewarm | normal quiescent dissipation at ±24 V |

The old rig also produced movement. It did so with a hot amplifier and a hot
coil. Movement was never the test; staying cold is.

### Power-up sequence that worked

1. 12 V on the UC2 board — **check this first, every time.** A missing 12 V
   leaves ~150 mV on the signal headers and imitates a dead output stage
   perfectly. It cost an afternoon.
2. Command both axes to 0 V and keep the port open to hold them there.
3. Signal plugs on, then 24 V, hand on the switch, 15 s.
4. Mirror settles to centre, one click, then silence. Anything continuous is
   the servo oscillating — switch off.
5. Touch both galvos and both drivers before commanding anything.

### Which mirror is which

The two scanners sit on one L-bracket, turned 90° against each other and
offset in height — the usual X-Y pair, the beam going from the first mirror
to the second.

| | Mirror | Shaft | Beam sweeps |
|---|---|---|---|
| **DAC A** (X) | **upper** | vertical | horizontally |
| **DAC B** (Y) | **lower** | horizontal | vertically |

Upper and lower was read off the rig; the sweep directions follow from the
shafts, since a mirror on a horizontal shaft tilts the beam up and down.
**Both hold only for the bracket as mounted** — turn it in the beam path and
they turn with it.

The firmware treats **Y as the fast axis**, so as wired the sheet stands
vertical and DAC A pushes it sideways through the sample. For a horizontal
sheet, swap the two signal plugs or rotate the bracket.

Worth labelling the two drivers `A` and `B` physically — the scanners are
identical and nothing on them records which is which.

---

## 4. Galvo driver board (red, TDA2030AL, ±15 V nominal) — replaced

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

## 5. Galvo — HT-X24439 on a `REV-A3.` adapter board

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

## 6. Galvo ↔ driver wiring (old red board) — 4 and 5 cross

| Galvo | → | Driver | |
|---|---|---|---|
| 1 | → | 1 | photodiode |
| 2 | → | 2 | photodiode |
| 3 | → | 3 | detector reference |
| **5** | → | **4** | ground |
| **4** | → | **5** | AGC, the detector LED |
| 6 | → | 6 | MOT+ |
| 7 | → | 7 | MOT− |

Settled by ringing out the set's own factory cable, which crosses exactly
these two: driver pin 4 lands on galvo pin 5, and driver 3↔4 reads 0.2 Ω --
the galvo's own 3↔5 ground bridge seen through the cable.

Ground and the detector reference sit on different positions at the two ends,
which is the whole reason for the crossing. Wired straight through, one
photodiode is grounded and one detector line is shorted, and the servo then
has no position feedback at all: it runs to an end stop and heats, whatever
the polarity.

### Identifying the detector

`AGC` carries the detector's infrared LED, and that is how to find it: under
power, it stands about **1.1 V** above the detector reference, where a silicon
photodiode reaches at most 0.7 V. In resistance mode it is invisible -- a
meter's Ω range cannot forward-bias an LED -- which is why it was mistaken for
a dead line for weeks.

### Coil polarity

Not measurable: the winding is symmetric and the `REV-A3.` board carries no
labels. Found by trying, two seconds per attempt:

| | |
|---|---|
| mirror centres and stays cold | correct |
| mirror at an end stop, coil heats | swap **one** pair, 6/7 or 1/2 -- never both |

A sweep running in the wrong direction is a separate matter, fixed at the
signal input (`+` against `−`), not at the coil.

## 7. Limits

| | |
|---|---|
| Coil current | 700 mA average max (manual) |
| Galvo temperature | switch off above 45 °C (manual) |
| Scanner signal input | ±5 V differential, 200 kΩ — enforced in software by `SCANNER_INPUT_V` |
| Driver supply | ±15 V nominal, running on ±12 V here |
| Heatsink | the driver's black bracket must stay on — it is the TDA2030's heatsink |
