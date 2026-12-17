# Galvo scanner — firmware and bench tools

Everything needed to exercise the light-sheet galvo: the two firmwares for the
UC2 board's microcontroller, and the host-side scripts that drive them.

## What goes with what

The two firmwares speak **different protocols**, so each has its own tool.
Pointing the wrong script at the wrong firmware gets you silence, not an error.

| Firmware | Where | Talk to it with |
|---|---|---|
| **Production** — openUC2 LaserScanner, renders a scan | [`../../galvo/`](../../galvo/README.md) | `galvoctl.py`, `selftest.py` |
| **Minimal** — writes one number to the DAC, nothing else | [`../../galvo_test/`](../../galvo_test/README.md) | `testfw.py` |

Both target the same hardware: a Seeed XIAO ESP32-S3 on the UC2 galvo board,
driving an MCP4822 over SPI into an LM324 output stage.

Build and flash instructions are in each firmware's README. Both need
`--no-stub` when flashing with esptool; PlatformIO's upload fails on this
board at the flash-verify step.

## The tools

### `galvoctl.py` — the main one

```bash
python galvoctl.py status                   # what the board reports
python galvoctl.py hold 0v                  # park at 0 V and stay there
python galvoctl.py steps --volts 1          # staircase, paced for a meter
python galvoctl.py toggle --volts 0.5       # square steps: audible, tangible
python galvoctl.py sweep --volts 1 --hz 150 # continuous scan
python galvoctl.py calibrate                # measure the code→volts line
python galvoctl.py fit 1024:6.11 3071:2.01  # turn readings into constants
```

`--port` defaults to COM7, `--axis` to Y. Needs `napari_lsft` importable.

### `selftest.py` — walks the whole chain

Pyserial only, no napari. Runs the board through identify, staircase and
sweep in one go, so a failure lands in one place.

### `testfw.py` — for the minimal firmware

Plain line protocol (`v y 1.5`, `tri y 1.0 10`, `stop`). Use it when you need
to rule the renderer out entirely: if the mirror does not move under the
minimal firmware, the fault is in the analogue chain, the driver or the
wiring — it cannot be the scan engine.

## Things that cost us weeks

Written down because each of these produced a confident wrong answer.

**Code 2048 was not the middle.** With the DAC at gain 1x — the firmware's
setting until 2026-12 — the output was unipolar: 0 V at code **4068**, full
deflection at **1571**, voltage *falling* as the code rises. Parking at 2048
put 4 V on a scanner rated ±5 V — 80 % deflection, held continuously. That is
what ran the coil and the amplifier hot.

Since 2026-12 the firmware runs the DAC at gain 2x and the output is bipolar:
**+5 V at 786, 0 V at 2034, −5 V at 3282** — predicted from the gain-1x line
and the schematic, until `calibrate` and `fit` confirm it (PINOUT.md,
"Bipolar output"). The firmware reports its mapping in `/galvo_get`, and
`napari_lsft`, `galvoctl.py` and `selftest.py` refuse a board that reports a
different one. `testfw.py` drives the separate `galvo_test` firmware, which
still assumes its own model — do not use it on a connected driver.

**Measure differentially.** `+` against `−` at the driver's signal input,
never one leg against ground. The legs sit symmetrically about ground, so a
single-ended reading shows half the real swing and tempts you to conclude the
output stage has lost gain.

**Both polarities, always.** A single-direction resistance reading through a
semiconductor means nothing. MOT+ against MOT− reads 0 Ω one way and kΩ the
other — that is the output stage's body diode, not a short. The same artefact
makes grounded and non-grounded pins look identical.

**Ω mode cannot see an LED.** The detector's infrared LED needs about 1.2 V to
conduct and a meter's resistance range cannot supply it, so the AGC line looks
dead. Under power it stands ~1.1 V above the detector reference, where a
silicon photodiode reaches at most 0.7 V. That is how to tell them apart.

**Detector inputs may be virtual grounds.** Measuring voltage on the
photodiode lines while the driver is connected tells you nothing — a
transimpedance input holds them near zero whether the detector works or not.
To test the detector itself, drive its LED from a bench supply through a
220 Ω resistor with the driver disconnected, and read the photodiodes open
circuit while turning the shaft by hand.

**Silence is not failure.** Sound comes from acceleration. A slow smooth
sweep is nearly inaudible at the same amplitude where a stepped command
clicks clearly. Use `toggle`, not `sweep`, to find out whether the mirror
moves at all.

**A hot amplifier with a cold galvo means no current is flowing.** Full rail
voltage at the output with nothing warm is an open load, not a working drive.
A hot galvo means current, which is the only evidence that the coil is
actually being driven.

## Limits

| | |
|---|---|
| Scanner signal input | ±5 V differential, 200 kΩ |
| Coil current | 700 mA average maximum |
| Galvo temperature | switch off above 45 °C |
| Driver supply | ±15 V nominal, ±12 V from `GALVO PWR` here |

Connector and pin assignments are in [`../../PINOUT.md`](../../PINOUT.md),
all of it established by measurement on this rig.
