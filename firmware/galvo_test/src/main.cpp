// Minimal DAC exerciser for the UC2 galvo board (Seeed XIAO ESP32-S3).
//
// Why this exists: the production firmware in ../galvo/ renders a frame
// buffer, services serial once per frame and keeps a pile of scan state. When
// the mirror does not move, none of that can be ruled out. This sketch does
// one thing -- put a number on the MCP4822 -- so a silent galvo here means the
// fault is in the analogue chain or the wiring, never in the firmware.
//
// It is deliberately not compatible with the production serial protocol. Talk
// to it with ../tools/galvo_test.py, or by hand in a serial monitor at 115200:
//
//     ?                  print the current state
//     x 2048             hold DAC A (X) at a code
//     y 2048             hold DAC B (Y) at a code
//     v y 1.5            hold an axis at a voltage instead of a code
//     tri y 1.0 10       triangle on Y, +/-1.0 V, 10 Hz
//     stop               back to mid-scale, both axes
//
// Codes are clamped to CODE_MIN..CODE_MAX, the +/-5 V the scanner accepts --
// the board itself spans +/-10 V, and the extra range only presses the mirror
// against its end stop. Same limit as SCANNER_INPUT_V in _devices/galvo.py.

#include <Arduino.h>
#include <SPI.h>

// Pin map of the UC2 galvo board, copied from ../galvo/src/SPIRenderer.h
// (the IS_XIAO_UC2GALVOBOARD branch). D-numbers are the XIAO silkscreen.
static const int PIN_SCK  = 7;  // D9
static const int PIN_SDI  = 9;  // D8
static const int PIN_CS   = 8;  // D10
static const int PIN_LDAC = 6;  // D7

static const uint16_t CODE_MID = 2048;
static const uint16_t CODE_MIN = 1024;  // -5 V
static const uint16_t CODE_MAX = 3071;  // +5 V

// What the board's output stage spans across the full 12-bit range.
static const float BOARD_FULL_SCALE_V = 10.0f;

// 2 MHz, not the MCP4822's 20 MHz maximum: transfers are 16 bits, so the
// cost is nil and the margin against trace capacitance is worth having.
static const uint32_t SPI_HZ = 2 * 1000 * 1000;

static SPIClass dacBus(FSPI);

struct Sweep {
  bool     running = false;
  bool     onY     = true;   // Y is the fast axis in the production firmware
  uint16_t lo = CODE_MID, hi = CODE_MID;
  int16_t  step = 1;
  uint32_t intervalUs = 1000;
  uint32_t lastUs = 0;
  uint16_t code = CODE_MID;
} sweep;

static uint16_t heldX = CODE_MID, heldY = CODE_MID;

static uint16_t clampCode(long code) {
  if (code < CODE_MIN) return CODE_MIN;
  if (code > CODE_MAX) return CODE_MAX;
  return (uint16_t)code;
}

static uint16_t voltsToCode(float volts) {
  return clampCode(lroundf((volts / BOARD_FULL_SCALE_V + 1.0f) * 4095.0f / 2.0f));
}

static float codeToVolts(uint16_t code) {
  return (code / 4095.0f * 2.0f - 1.0f) * BOARD_FULL_SCALE_V;
}

// One MCP4822 write: A/B select, gain 1x, output active, 12 bits of data.
// 0x3 and 0xB are the same command nibbles the production firmware uses.
static void writeChannel(bool channelB, uint16_t code) {
  const uint16_t word = ((channelB ? 0xB : 0x3) << 12) | (code & 0x0FFF);
  digitalWrite(PIN_CS, LOW);
  dacBus.transfer16(word);
  digitalWrite(PIN_CS, HIGH);
}

// Both channels are latched together by one LDAC pulse, so X and Y never
// step at different instants.
static void writeBoth(uint16_t codeX, uint16_t codeY) {
  writeChannel(false, codeX);
  writeChannel(true, codeY);
  digitalWrite(PIN_LDAC, LOW);
  delayMicroseconds(1);
  digitalWrite(PIN_LDAC, HIGH);
}

static void applyHeld() { writeBoth(heldX, heldY); }

static void status() {
  Serial.printf("X %4u (%+.2f V)   Y %4u (%+.2f V)\n",
                heldX, codeToVolts(heldX), heldY, codeToVolts(heldY));
  if (sweep.running) {
    Serial.printf("Sweep auf %c: %u..%u (%+.2f..%+.2f V), Schritt %d alle %lu us\n",
                  sweep.onY ? 'Y' : 'X', sweep.lo, sweep.hi,
                  codeToVolts(sweep.lo), codeToVolts(sweep.hi),
                  sweep.step, (unsigned long)sweep.intervalUs);
  } else {
    Serial.println("Sweep: aus");
  }
}

static void startTriangle(bool onY, float amplitudeV, float hz) {
  if (hz <= 0.0f) hz = 1.0f;
  sweep.onY = onY;
  sweep.lo  = voltsToCode(-fabsf(amplitudeV));
  sweep.hi  = voltsToCode(+fabsf(amplitudeV));
  if (sweep.hi <= sweep.lo) {
    Serial.println("Amplitude zu klein");
    return;
  }
  // A triangle covers the span twice per period. Pick the step so that one
  // sample lands every 50 us at most -- fine enough that the galvo sees a
  // ramp rather than a staircase, coarse enough not to starve the loop.
  const uint32_t span = sweep.hi - sweep.lo;
  uint32_t samples = (uint32_t)(1e6f / (hz * 50.0f));
  if (samples < 2) samples = 2;
  sweep.step = (int16_t)max<uint32_t>(1, span / max<uint32_t>(1, samples / 2));
  sweep.intervalUs = (uint32_t)(5e5f / (hz * (span / (float)sweep.step)));
  if (sweep.intervalUs < 20) sweep.intervalUs = 20;
  sweep.code = sweep.lo;
  sweep.lastUs = micros();
  sweep.running = true;
  status();
}

static void handleLine(String line) {
  line.trim();
  if (!line.length()) return;
  line.toLowerCase();

  if (line == "?" || line == "status") { status(); return; }

  if (line == "stop") {
    sweep.running = false;
    heldX = heldY = CODE_MID;
    applyHeld();
    Serial.println("gestoppt, beide Achsen auf Mitte");
    return;
  }

  char axis = 0;
  long code = 0;
  float a = 0, b = 0;

  if (sscanf(line.c_str(), "x %ld", &code) == 1) {
    sweep.running = false; heldX = clampCode(code); applyHeld(); status(); return;
  }
  if (sscanf(line.c_str(), "y %ld", &code) == 1) {
    sweep.running = false; heldY = clampCode(code); applyHeld(); status(); return;
  }
  if (sscanf(line.c_str(), "v %c %f", &axis, &a) == 2) {
    sweep.running = false;
    if (axis == 'x') heldX = voltsToCode(a); else heldY = voltsToCode(a);
    applyHeld(); status(); return;
  }
  if (sscanf(line.c_str(), "tri %c %f %f", &axis, &a, &b) == 3) {
    startTriangle(axis != 'x', a, b);
    return;
  }
  Serial.println("unbekannt. Befehle: ? | x <code> | y <code> | v <x|y> <volt> "
                 "| tri <x|y> <volt> <hz> | stop");
}

void setup() {
  Serial.begin(115200);

  pinMode(PIN_CS, OUTPUT);
  digitalWrite(PIN_CS, HIGH);
  pinMode(PIN_LDAC, OUTPUT);
  digitalWrite(PIN_LDAC, HIGH);

  dacBus.begin(PIN_SCK, -1, PIN_SDI, -1);
  dacBus.beginTransaction(SPISettings(SPI_HZ, MSBFIRST, SPI_MODE0));

  // Park both mirrors before anything else can command a position.
  applyHeld();

  // The S3 enumerates as USB-CDC; the host is not listening yet at this point.
  delay(1500);
  Serial.println("\nUC2 Galvo DAC-Test");
  Serial.println("Befehle: ? | x <code> | y <code> | v <x|y> <volt> "
                 "| tri <x|y> <volt> <hz> | stop");
  status();
}

void loop() {
  static String line;
  while (Serial.available()) {
    const char c = (char)Serial.read();
    if (c == '\n' || c == '\r') { handleLine(line); line = ""; }
    else if (line.length() < 64) line += c;
  }

  if (sweep.running) {
    const uint32_t now = micros();
    if (now - sweep.lastUs >= sweep.intervalUs) {
      sweep.lastUs = now;
      int32_t next = (int32_t)sweep.code + sweep.step;
      if (next >= sweep.hi) { next = sweep.hi; sweep.step = -sweep.step; }
      else if (next <= sweep.lo) { next = sweep.lo; sweep.step = -sweep.step; }
      sweep.code = (uint16_t)next;
      if (sweep.onY) writeBoth(heldX, sweep.code);
      else           writeBoth(sweep.code, heldY);
    }
  }
}
