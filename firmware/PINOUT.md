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
other at 0 V, driver disconnected.

They are silkscreened **`J1005`**, marked `L`, and **`J1006`**, marked `R`,
both XH bodies. Use those designators: they are printed on the board and
cannot be mixed up, where “horizontal” and “vertical” depend on how the
board is mounted.

**Pin 1 is the end nearest the XIAO module** — on the horizontal header the
pin closest to the chip, on the vertical header the topmost one — then 2 and
3 away from it. An earlier version of this file put pin 1 at the outer pin
nearest the board edge, which is the opposite end and wrong.

| Pin | Function | Reads, at a commanded +2 V |
|---|---|---|
| **1** | **GND** | 0 V |
| **2** | **`+`** | +1 V |
| **3** | **`−`** | −1 V |

All three pairs were read on both headers and agree on one solution; there is
no second reading of the numbers. **The middle pin is `+` on both** — re-confirmed
at the board 2026-12-16.

**GND is an outer pin, not the middle one.** An earlier version of this file
claimed the opposite. Wired that way, an op-amp output lands on the driver's
reference.

The legs sit symmetrically about ground, so each one against GND shows half
the commanded swing. Only 2 against 3 gives the full 2 V — which is why a
single-ended reading looks like lost gain.

Getting `+` and `−` the wrong way round is **harmless**: the mirror deflects
to the other side of centre, same current, same limits. Confusing either leg
with GND is not.

**At DAC gain 1x the signal output is unipolar, not ±10 V** — the firmware's
setting until 2026-12; see *Bipolar output* below for gain 2x. Measured at the
driver's input, five codes across the range fit a straight line to within
46 mV:

    V = 8.147 V − 2.0027 mV × code

So 0 V sits at **code 4068**, full deflection (+5 V) at **code 1571**, and
voltage *falls* as the code rises. Code 2048 — the obvious "middle" — puts
4 V on the scanner, 80 % of full deflection: that is what held the mirror
against its stop and cooked the driver for weeks. The constants live in
`napari_lsft/_devices/galvo.py`; re-measure with `tools/galvo_test.py` if the board is
ever swapped.

### Bipolar output (DAC gain 2×) — predicted, measured 2026-12-17

The output stage in the upstream schematic (`openUC2-LaserScanner/KICAD`) is
a difference amplifier of about 4 (LM324, 20 kΩ / 10 kΩ) between a
**2.048 V reference (ADR5040)** and the DAC:

    V = 4 × (2.048 V − V_dac)

At gain 1x the MCP4822 spans only 0…2.048 V, never passes the reference, and
the output can only be positive — the unipolar line above, whose intercept
8.147 V is 4 × 2.037 V. At **gain 2x** (GA bit 0, command nibbles `0x1` /
`0x9` instead of `0x3` / `0xB`) the DAC spans 0…4.096 V, the reference sits
mid-range, and the same stage swings both ways:

    V = 8.147 V − 4.0054 mV × code        (predicted: same intercept, twice the slope)

| Code | Predicted |
|---|---|
| 786 | +5 V |
| 2034 | 0 V — rest |
| 3282 | −5 V |
| 0 / 4095 | +8.15 V / −8.25 V — beyond the driver, never written |

Each leg then swings ±4.1 V against GND at most, well inside the LM324's
range on the board's ±12 V. "Code 2048 is mid-scale" — the model that cooked
the first driver — becomes nearly true, which suggests gain 2x is what the
board was designed for.

Branch `feat/bipolar-galvo` switches the firmware, `napari_lsft` and the tools
to it together:

- **Window.** The firmware writes only codes 786…3282 (`galvoSafeCode()`), and
  `/galvo_act` *refuses* — not clamps — any position or scan limit outside
  them. A client still sending the gain-1x 0 V code 4068 gets an error, not
  −5 V.
- **Handshake.** `/galvo_get` reports `DAC_ZERO`, `DAC_POS_5V`, `DAC_NEG_5V`.
  `napari_lsft`, `galvoctl.py` and `selftest.py` refuse a board that reports a
  different mapping — so neither old firmware with the new plugin, nor the
  reverse, can send a single position.
- **Stored scan window.** One saved by a gain-1x firmware is outside the window
  and is dropped back onto 0 V at boot.
- **Speed limit** in codes halves (32 codes, 250 codes/ms), so it stays at
  ≈0.13 V a step and ≈1 V/ms.

**Measure before using it with the drivers powered**, in this order:

| # | Setup | Action | Expected |
|---|---|---|---|
| 1 | 24 V **off**, signal plugs **pulled** from the drivers, meter on `+`/`−` of `J1006` | flash `feat/bipolar-galvo`, power the board | ≈0 V on both headers after boot |
| 2 | same | `galvoctl.py status` | reports `DAC_ZERO 2034`, `DAC_POS_5V 786`, `DAC_NEG_5V 3282` |
| 3 | same | `galvoctl.py --axis X calibrate`, read each step; same with `--axis Y` | five readings from ≈+4 V to ≈−4 V, falling |
| 4 | — | `galvoctl.py fit <code:volts …>` | residual < 0.1 V; 0 V within ±10 codes of 2034, ±5 V within ±15 codes of 786 / 3282 |
| 5 | if 4 differs | put the fitted line into `_devices/galvo.py` (`DAC_V_*`) and the three codes into `SPIRenderer.h`, rebuild, repeat 1–4 | — |
| 6 | plugs on, 24 V on (switch-on sequence above) | hold ±0.5 V, then a ±0.5 V sweep | mirror swings both sides of rest; galvos cold after a minute |

If step 1 shows anything but ≈0 V, or step 3 does not cross zero, go back to
the `fix/no-reset-on-open` firmware (gain 1x) — the prediction is wrong.

**Measured 2026-12-17**, steps 1–4. Driver 24 V unplugged; the signal plugs
stayed on the unpowered drivers (200 kΩ, no measurable effect on the
op-amp-driven lines).

| | `J1005` — DAC A (X) | `J1006` — DAC B (Y) |
|---|---|---|
| At rest, code 2034 | 16.1 mV | 2.3 mV |
| `galvoctl.py status` | `DAC_ZERO 2034`, `DAC_POS_5V 786`, `DAC_NEG_5V 3282`; stored gain-1x scan window dropped to 2034 at boot | — |

`calibrate`, pin 2 (`+`) against pin 3 (`−`):

| Code | 1036 | 1535 | 2034 | 2533 | 3032 |
|---|---|---|---|---|---|
| DAC A (X), `J1005` | +3.98 V | +1.98 V | −0.016 V | −2.00 V | −4.00 V |
| DAC B (Y), `J1006` | same within the meter's reading, not written down | | | | |

Fit, DAC A: **V = 8.117 V − 3.996 mV × code**, worst residual < 10 mV — 0 V at
code **2031**, +5 V at **780**, −5 V at **3282**. Within 3 codes of the
prediction at zero; at +5 V the firmware's 786 gives +4.98 V, the safe side.
The constants stay as predicted. Polarity is as at gain 1x: a low code makes
pin 2 positive. (The meter first read −3.98 V at 1036 with black on pin 2 —
the probes, not the board.) X is on `J1005`, Y on `J1006`, as in section 3.

Step 6 — drivers powered — is still open.

**Which header is which DAC — settled 2026-11-04.** Driving one DAC alone at
2 V with the other at 0 V, both chains wired, the pairing is unambiguous:
**DAC A moves the lower mirror, DAC B the upper one.** Section 3 has the
table and how it was taken.

**The silkscreen is wrong on one header and right on the other.** Read from
the pin nearest the XIAO module, **`J1005`** prints
`GND` `−` `+` — the two signal legs the wrong way round against the
measurement above, which gives `GND` `+` `−`. **`J1006`** prints
`GND` `+` `−` from the top down, and there the legend agrees with the meter.

So the two connectors cannot be wired from the same printed legend, and a
cable that is correct on one is reversed on the other. Reversed `+`/`−` is
survivable — the mirror deflects the other way, same current — and it does
**not** announce itself by standing still: a differential input fed a
swapped pair still moves the mirror. Only a meter tells you.

**The counting direction is settled**: GND sits at the end nearest the
XIAO — confirmed on the rig by following the cable's GND wire, and
consistent with the +2 V read across `+`/`−` at the driver, which a GND
mix-up would have turned into roughly 1 V.

Confusing a signal leg with GND is the one mistake here that costs hardware:
the leg then sits on the driver's reference, which is internally tied to its
ground, and an LM324 output works into a short.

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

### Specifications (seller's page, 40K-HT, read 2026-12-17)

| | |
|---|---|
| Driver supply | ±24 V DC |
| Analogue input | **±5 V** (±10 V a factory option), differential, 200 kΩ ±1 % |
| Scan angle | ±30° optical max, **±20° as shipped** |
| Small-step response | ≤ 0.5 ms; "40 Kpps" |
| Operating current | **1 A mean**, 2.5 A peak |
| Coil | 3.8 Ω ±10 %, 180 µH; coil temperature ≤ 95 °C |
| Position signal | 0.33 V/° |
| Operating temperature | 0…45 °C |

With ±5 V = ±20° optical = ±10° mechanical, 1 V is 2° mechanical (nominal,
not measured here). The Stand 6 raytrace (`LSFT_inventor/optik/ERGEBNIS.md`)
gives the sheet 0.87 mm (galvo 1, X) / 0.86 mm (galvo 2, Y) of travel per
*mechanical* degree, loss-free to ±3° / ±4° mechanical — about ±1.5 V / ±2 V.
So 1 V ≈ 1.7 mm of sheet travel; the plugin shows this next to the sweep
settings (`sheet_geometry()` in `_devices/galvo.py`). The 700 mA in section 7 comes
from an earlier manual; it is the stricter figure and stays the limit.

### Signal

Straight from the UC2 board's `GALVO SIG` headers, `+` to `+`, `−` to `−`,
GND to `G`. The pin *order* differs between the two boards, so the cable is
not a straight-through: GND is an outer pin on the UC2 side.

**Three wires per plug** — red, yellow and black, all three pins populated on
both headers, confirmed 2026-12-16. GND really is carried; the pair does not
float at the driver input.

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

### Power-up and power-down sequence

1. 12 V on the UC2 board — **check this first, every time.** A missing 12 V
   leaves ~150 mV on the signal headers and imitates a dead output stage
   perfectly. It cost an afternoon.
2. **The board holds 0 V from boot by itself** — since 2026-12-09, measured
   2026-12-16. No host process is needed to establish it, and closing the
   port no longer parks the mirrors at 4 V. The `galvoctl.py` hold is a
   convenience for commanding positions, not a safety measure, and never was.
3. **If a script is going to run, open its serial port now** — before the
   24 V, not after. Any program that toggles DTR/RTS resets the S3 when it
   opens or closes COM7 (serial monitors, ImSwitch, esptool, older copies of
   these tools). `napari_lsft` and `tools/galvo/*.py` hold both lines low
   since 2026-12-17 and should not reset it at all — but that is not yet
   measured (see *Reset-free port and boot park* below), so the rule stands
   until it is. Keep the port open until the 24 V are off again.
4. Signal plugs on, then 24 V, hand on the switch, 15 s.
5. Mirror settles to centre, one click, then silence. Anything continuous is
   the servo oscillating — switch off.
6. Touch both galvos and both drivers before commanding anything.

**Shutting down:** 24 V off *first*, before anything else is touched. The
reason changed in December 2026 but the rule did not: the board now holds
0 V without a host, so no process can strand the mirrors at 4 V — but the
power-up window below is still unmeasured, and the supply being off is the
only thing that covers it. Same rule for any rewiring.

### Which mirror is which

The two scanners sit on one L-bracket, turned 90° against each other and
offset in height — the usual X-Y pair, the beam going from the first mirror
to the second.

| | Mirror | Marked on the rig | `GALVO SIG` header | Beam sweeps |
|---|---|---|---|---|
| **DAC A** (X) | **lower** | red **`A`** | **`J1005`** (`L`) | **horizontally** |
| **DAC B** (Y) | **upper** | blue flag | **`J1006`** (`R`) | **vertically** |

Both scanners are flagged on the rig: a **red** marker on the lower one,
labelled `A`, and a **blue** one on the upper. The lower is the scanner fed
from `J1005`. The two are identical and carry nothing else
that distinguishes them, so those flags are the primary record — this table
only repeats them.

Measured 2026-11-04: each DAC driven alone at 2 V against 0 V on the other,
both chains fully wired, 100 s per axis, watching which mirror moved. One
axis per run — alternating blocks inside a single run proved too easy to
lose track of, and three attempts at it produced no usable answer.

**An earlier version of this table had the two mirrors the other way
round.** It was read off a photograph rather than measured.

**The sweep directions were wrong until 2026-12-16**, and in exactly the
same way as the mirror assignment before them: inferred rather than seen.
They had been read off the shaft orientations, which predicted the opposite
of what the beam does.

Seen with the green laser on the rig: driving **X** alone between 0 V and
+3 V, eight steps of three seconds each, moves the spot **sideways**. The
long window was the point — a 24 s run on 2026-12-16 produced two reports
that could not both be true, because the phases were shorter than the lag
between seeing something and writing it down. Give each axis a minute.

The **shaft column is therefore gone** from the table above. It was the
basis of the wrong prediction, so it is not evidence; if the orientations
are ever wanted, read them off the rig afresh.

All of it holds only for the bracket as mounted — turn it and they turn
with it.

The firmware treats **Y as the fast axis**, which as wired is the **upper**
mirror — the one that sweeps *vertically*. A sheet that has to lie flat is
therefore formed by the **lower** mirror, DAC A.

That needs no re-plugging. `configure_sheet(axis="X")` parks Y and makes
DAC A the swept axis; every sweep on 2026-12-16 was run that way.

Label the upper one `B` as well, so neither depends on memory.

### Scanning: the point count sets the rate

First continuous sweeps, 2026-12-16. They run in the firmware's own scan mode
— `configure_sheet()` sets the limits, `{"SINGLE": false}` starts it — not
word by word over serial. The board scans by itself; the host only watches.

**`tPixelDwelltime` is not what governs the rate.** A sweep over 0…+3 V with
`STEP_X = 8` makes 188 stops. Asked for 60 Hz, i.e. 88 µs a stop, it visibly
crawled: the spot wandered instead of fusing into a line, so it ran under
about 20 Hz. That puts the firmware's own cost near **half a millisecond per
point**, which swamps any dwell shorter than itself. The galvo README says
the same from the other side: ~900 Hz is reachable *with few points*.

So a light sheet is set up by **raising `STEP`**, not by shortening the dwell.
Two dozen stops across the sweep are plenty — the mirror's inertia smooths
what is left of the staircase.

### Light-sheet sweep (`/sheet_act`) — 2026-12-17, not yet run on the rig

The raster scan above sets its rate through point count and dwell, and it
sweeps as a sawtooth: every line restarts at one end. For the light sheet the
firmware now has its own mode. One `/sheet_act` command gives axis, centre,
width, **frequency in Hz** and **shape**. The waveform is computed from the
clock, so the frequency is exact whatever a point costs (~25 µs at the 2 MHz
SPI clock). Every word still goes through `sendCodes()` (±5 V window, speed
limit).

Shape is `ROUND`, the fraction of each period spent turning round:

| `ROUND` | Shape | Illumination | On the scanner | Max rate at 1.7 mm (±0.5 V) |
|---|---|---|---|---|
| 0 | triangle | even over the whole length | sharp reversals | 512 Hz |
| 0.3 | rounded triangle (default) | even over the central 79 % | smooth reversals | 456 Hz |
| 1 | sine | ends brighter | gentlest | 326 Hz |

The maximum is the speed limit (≈1 V/ms): `f_max = 250 codes/ms ÷ (V × width/2)`
with V = 4 for a triangle and 2π for a sine. A faster request is lowered to
it, and the reply says what runs. Raising the limit is a separate step, each
one checked against galvo temperature.

Any `SINGLE` command ends the sweep; it is never stored, so a reboot comes up
at rest. `napari_lsft` drives it in mm (sheet length, shift, position) and Hz.

### Camera trigger (`/trig_act`) — 2026-12-22, not yet run on the rig

One pulse on the FRAME output (GPIO4, 3.3 V) at the start of the next sweep,
once per request. A sweep start noticed more than 200 us late is skipped for
the next one. Wiring to a Daheng MER2-U3 camera (8-pin I/O connector):

| Galvo board, SMA "Frame" | Camera |
|---|---|
| centre | pin 5, Line2 (high from 1.9 V) |
| shield | pin 2, GPIO GND, connected first |

Not to Line0 (pin 1): that input needs at least 5 V. The camera's "-L"
versions have no trigger input. Wire it with everything unpowered.

### The sweep is one-sided

0 V is the mirror's mechanical centre, and this board cannot go below it: at
code 4095, the far end of the range, the output is **−54 mV**. The scanner
itself would take ±5 V and deflect both ways; the output stage reaches only
one of them. "Differential" describes how the signal is carried — each leg
swings half the amplitude either side of ground — not that the difference
between them can change sign. It cannot: pin 2 never falls below pin 3.

- **Align on mid-sweep, not on the rest position.** A 0…+5 V sweep whose
  centre at +2.5 V sits on the optical axis is optically the same as ±2.5 V
  about that axis. The rest position then lies at one edge of the sheet,
  which is harmless but surprising the first time.
- **Which side is a wiring choice.** Swap `+` and `−` at the driver and the
  same sweep runs the other way.
- **Half the scanner's travel is unreachable, and it does not matter.** The
  optics pass ±4° (CAD `LIESMICH.md`, Stand 6); half the travel is several
  times that.

Making it two-sided means shifting the offset term of the output stage. The
rails would allow it — the TPS5430's −12 V is measured present — and it would
also free the 3.1 V of span now wasted above +5 V. The schematic is upstream
in `KICAD/`, which was deliberately not vendored.

### Thermal, with a scan actually running

| Run | Galvos | Drivers |
|---|---|---|
| 0…+0.5 V, 50 Hz, 15 s | cold | lukewarm |
| 0…+3 V, 15 s, then 30 s | cold | lukewarm |

Lukewarm drivers are the quiescent dissipation at ±24 V and would be there
with the mirrors standing still. **Scanning did not warm the galvos at all**
— which is what the November criterion asks for, now under the heaviest load
this rig has carried.

### Nothing in the set is defective

The upper scanner stayed silent for a full session and looked like dead
hardware. It was not. Each part was proved good by moving it into a position
already known to work, one swap at a time:

| Suspect | Test | Result |
|---|---|---|
| Upper galvo + 7-pin cable | run from the **lower** driver | moves |
| Upper driver | run from the header the lower driver used | moves |
| Second `GALVO SIG` header | run the upper chain from it | moves |

What remains is the original signal cable to the upper driver, or a plug
that was never properly seated. **Both galvos, both drivers and both outputs
work** — worth stating plainly after the first driver was destroyed.

The method matters more than the result: swap one thing at a time, and
always move a *known-good* part into the suspect position. Driving the same
axis again at a different amplitude cannot distinguish any of these cases,
and several hours went into learning that.

### After every reset the board stood at 4 V — fixed, and measured

The single most dangerous property of this rig, found 2026-11-04 after
several mirrors "moved by themselves" with nothing commanded.

**Closing the serial port resets the S3**, and the firmware comes up with
`X_POS = Y_POS = 2048`. On a unipolar output that is **+4.05 V — 80 % of
full deflection, held continuously**, with no host attached to stop it.
Measured directly:

    0: X_POS=2048 (+4.05 V)  Y_POS=2048 (+4.05 V)  SINGLE=False
    after park: 4068 4068

So every `parked at 0 V, port closed` that `galvoctl.py` prints is undone a
moment later by the reset that closing the port causes. The mirrors snap to
4 V as the script exits. A session spent believing those messages left both
drivers at **40–50 °C** — far above the "lukewarm" of a working run, and the
same mechanism that destroyed the first driver.

**The rule:** the resting state of this rig is *24 V off*, not *no script
running*. Switch the supply off whenever no process is holding the port
open, and switch it on only after a hold is already running.

**And the hold itself is not a safeguard.** On 2026-11-04 the 3600 s hold
ended on its own five times, after a few minutes each, with exit code 0 and
the usual `parked at 0 V, port closed` — the sleep returns early, the port
closes, the board resets to 4 V. Nobody is watching when that happens. A
running hold is a convenience for taking measurements, not protection: the
only thing that protects the drivers is the supply being off.

**The fix**, in two steps.

First (November): the `X_POS`/`Y_POS` initialisers and their
`preferences.getInt` defaults were changed to **4068**. That was not enough:
it only governs SINGLE mode, `SINGLE` itself still came up `false` (the
`2048 / SINGLE=False` reading above), and the board then *scanned*
`0…2048` — **8.1 V down to 4.0 V** — from the moment it booted.

Second (2026-12-09), so the power-on state no longer depends on NVS or on a
host:

- **Boot always holds at 0 V.** `loadParameters()` no longer restores
  `SINGLE`, `X_POS` or `Y_POS`; it sets `SINGLE=true` and both positions to
  4068 every time. Scan ranges are still restored, but scanning starts only
  on an explicit `{"SINGLE": false}` or scan command.
- **No DAC word can exceed 5 V.** Every SPI write goes through
  `galvoSafeCode()` (`SPIRenderer.h`), which clamps codes to
  **1571…4095**, i.e. 0…+5 V. This covers scans, offsets, point clouds and
  SINGLE positions. The limits `GALVO_CODE_ZERO_V` / `GALVO_CODE_FULL_V`
  mirror `napari_lsft/_devices/galvo.py`; change both if the board is swapped.
- **The DAC is written at once.** The vendor's 4 s LDAC "test" in the
  renderer constructor is gone; the first DAC words after SPI init park
  both axes at 0 V.
- `tools/galvo/selftest.py` no longer parks at 2048 when it finishes, and its
  staircase, sweep and `--park` stay inside 0…5 V. `galvoctl.py calibrate`
  measures inside that window too.

**Verified on the rig, 2026-12-16.** Firmware flashed, board reset by closing
the serial port, 12 V on the UC2 board, 24 V off. Meter at both `GALVO SIG`
headers, red on `+` (the middle pin), black on `−`:

| Chain | Header | Reading | Codes off 4068 | Of full deflection |
|---|---|---|---|---|
| **A** — lower mirror | `J1005` (`L`) | **+40 mV** | 20 | 0.8 % |
| **B** — upper mirror | `J1006` (`R`) | **+25.6 mV** | 13 | 0.5 % |

What this replaced was 4.05 V, 2000 codes, 80 % of deflection — a factor of
100. At well under a percent the servo draws no appreciable holding current,
which is the condition for the galvos staying cold.

Both channels read the *same* sign, so this is not per-channel amplifier
offset: code 4068 simply sits a few codes below the true zero crossing. 40 mV
is inside the 46 mV to which the straight-line fit above is known at all, so
there is nothing here to correct — and nothing that would be worth the risk of
re-deriving the constants against live drivers.

Two cross-checks came out of the same session, both worth repeating whenever
this is measured again:

- **One leg against GND reads half the differential** (12.5 mV on B against
  25.6 mV across the pair), exactly as the symmetric arrangement about ground
  predicts. A GND mix-up would have shown the *same* value on both.
- **`+` is the middle pin**, GND an outer one — confirmed again here, against
  the earlier version of this file that had GND in the middle.

Reversing the probes gives −40 mV and means nothing; the first reading of
chain A was taken that way. Both readings were taken at the board, **ahead of
the cables**, so neither says whether a cable swaps `+` and `−`. That is
still unmeasured — and still harmless if it does.

Note what none of this rests on: the status reply. `/galvo_get` answered
`"SINGLE":true,"X_POS":4068,"Y_POS":4068`, but that echoes the firmware
variable. Only the meter speaks for the DAC.

**Still unverified, and the reason the 24 V-off rule stands:** the window
between power-up and the first DAC write (ESP32-S3 boot, a few hundred ms).
The MCP4822 comes up in shutdown, which on this inverted board most likely
reads as the *high-voltage* end. Measure it once with a scope on `+`/`−` at
the driver while switching 12 V on: if it shows a pulse towards 8 V, the
drivers must not be powered before the UC2 board has booted — a separate
switch or a relay enabled by the firmware, not a shared supply.

As before: the status reply echoes the firmware *variable*, not the DAC.
Confirm with a meter at the signal header right after a reset.

### Reset-free port and boot park — 2026-12-17, not yet measured

Two software changes aimed at the switch-on problem. Neither replaces the
24 V-off rule until the measurements below have been made.

**1. Opening the port no longer resets the S3 (host side).** The
USB-Serial/JTAG resets the chip when RTS is set while DTR is clear. pyserial's
default open asserts both lines one after the other, and Windows drops them
again on close — each passes through that state. `open_without_reset()` in
`napari_lsft/_devices/galvo.py` (and the same three lines in `selftest.py` and
`testfw.py`) sets `dtr = rts = False` *before* `open()`, so pyserial writes
them disabled into the DCB and they never change. `connect()` asks for
`/state_get` at once and waits out a boot only if that goes unanswered.
Expected side effects: settings survive a reconnect, and two `galvoctl.py`
calls back to back work. esptool still resets for flashing, by its own means.

**2. The firmware parks the DAC before anything else (board side).**
`app_main()` now builds the `SPIRenderer` first — its constructor ends with
both axes at code 4068 — and only then starts `Serial`, reads NVS and applies
the stored scan parameters. The two `printf`s in the constructor moved behind
the park: with no host attached the USB console can hold a `printf`. What
remains on a cold start is the ROM and bootloader, before any code runs.

**What only hardware can close:** that last window on a cold 12 V start. If
the MCP4822 really comes up in shutdown and the inverted stage turns that into
~8 V, no code reaches it in time; the cure is a supply switch or relay for the
drivers that the firmware enables after the park.

**To measure** (24 V off throughout, scope on `+`/`−` of `GALVO SIG`, the
middle pin is `+`; repeat on both headers):

| # | Action | Expected | If not |
|---|---|---|---|
| a | `galvoctl.py status`, twice in a row | both answer at once, no boot banner, trace flat | the client still resets the board — compare with b |
| b | open/close COM7 in a terminal that toggles DTR/RTS | reset visible on the console; trace flat | the soft reset disturbs the DAC — rule 3 is essential |
| c | 12 V off, 1 s, 12 V on, trigger on the rising 12 V | step to ≈0 V within the boot; note height and length of any pulse first | pulse towards 8 V → drivers on a separate, firmware-enabled supply |
| d | `{"SINGLE": false}` scan, then close the port with the client | scan keeps running after close | the close still resets the board |
| e | hold X at 4068, then at 1571 (`galvoctl.py hold`), scope on the X input | a ramp of about 5 ms, no step | the speed limit is not in the flashed firmware |

Step e checks the speed limit (section 7), not the switch-on behaviour.

If a, b and d are flat and c shows no pulse beyond the noise, steps 3 and the
"24 V off first" order can be relaxed to "12 V before 24 V". Record the
readings here with the date, as for the 0 V measurement above.

### The serial port disappears when the board is handled

COM7 vanished three times on 2026-11-04, each time right after cables were
moved — `list_ports` then shows **no ports at all**, not a busy one.
Re-seating the USB plug brings it back, same VID:PID `303A:1001`, same
serial.

Two consequences, both of which cost time here:

- **A silent port is indistinguishable from a dead output stage.** Before
  suspecting hardware, check that the port exists. One line does it:
  `python -c "import serial.tools.list_ports as lp; print([p.device for p in lp.comports()])"`
- **Losing USB resets the S3**, and the DACs come back at whatever the
  firmware sets, not necessarily 0 V — with the ±24 V live, that can leave a
  mirror deflected and drawing current unattended. Keep both axes commanded
  to 0 V while rewiring, and switch the 24 V off whenever the port is gone.

Related: two `galvoctl.py` calls back to back fail. Closing the port makes
the S3 re-enumerate, and the next open lands on a stale handle. Anything
touching both axes in sequence belongs in **one process, one connection**.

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
| Scanner signal input | ±5 V differential, 200 kΩ (40K-HT) — enforced in software by `SCANNER_INPUT_V` and the firmware's code window |
| Scan speed | at most ≈0.13 V per DAC write and ≈1 V/ms (gain 2x: 32 codes, 250 codes/ms): 0…5 V takes ≥ 5 ms, a full ±5 V sweep ≤ ≈50 Hz. Enforced on every DAC word by the firmware (`sendCodes()`, `SPIRenderer.h`) and mirrored in `_devices/galvo.py`. Conservative for a 40 Kpps scanner; the datasheet gives no large-signal bandwidth — raise only against a temperature run. |
| Driver supply | ±15 V nominal, running on ±12 V here |
| Heatsink | the driver's black bracket must stay on — it is the TDA2030's heatsink |
