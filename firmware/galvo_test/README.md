# Minimal DAC test firmware (UC2 galvo board)

One job: write a number to the MCP4822 and hold it. No frame buffer, no scan
engine, no JSON. If the mirror does not move under *this* firmware, the fault
is in the analogue chain, the driver or the wiring -- it cannot be the
renderer in [`../galvo/`](../galvo/README.md).

Pin map and the MCP4822 command nibbles (`0x3` for DAC A, `0xB` for DAC B,
gain 1x) are taken verbatim from `../galvo/src/SPIRenderer.h`, so the hardware
sees exactly what the production firmware would send.

## Build and flash

```bash
cd firmware/galvo_test
pio run -e UC2_3_Xiao -j 2
```

PlatformIO cannot upload to this board with the esptool *stub*. Flash with
`--no-stub`, the same way as the production firmware:

```bash
cd .pio/build/UC2_3_Xiao
python <platformio>/packages/tool-esptoolpy/esptool.py \
    --chip esp32s3 --port COM7 --no-stub \
    --before default_reset --after hard_reset write_flash -z \
    0x0 bootloader.bin 0x8000 partitions.bin 0x10000 firmware.bin
```

**Flashing this replaces the production firmware.** Re-flash `../galvo/` to
get the light sheet back.

## Commands

Line based, 115200 baud, or use [`../tools/galvo_test.py`](../tools/galvo_test.py).

| Command | Effect |
|---|---|
| `?` | print both axes and the sweep state |
| `x <code>` | hold DAC A at a raw code |
| `y <code>` | hold DAC B at a raw code |
| `v <x\|y> <volt>` | hold an axis at a differential voltage |
| `tri <x\|y> <volt> <hz>` | triangle of +/-volt at hz |
| `stop` | both axes back to mid-scale |

Codes are clamped to 1024..3071, the +/-5 V the generic 20 Kpps scanner
accepts. The board spans +/-10 V; the rest only presses the mirror against its
end stop. Same limit as `SCANNER_INPUT_V` in `napari_lsft/_devices/galvo.py`.
