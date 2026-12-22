#include <cstring>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"

#include "SPIRenderer.h"
#include "driver/spi_master.h"
#include "driver/gpio.h"
#include "driver/timer.h"
#include "esp_err.h"
#include "esp_log.h"

// For fast GPIO toggling on ESP32-S3:
#include "soc/gpio_struct.h" // Gives you GPIO.out_w1ts, etc.
#include "hal/gpio_types.h"
#include "esp_rom_sys.h" // For ets_delay_us()
#include "esp_timer.h"   // esp_timer_get_time() for the speed limit
#include <math.h>        // cosf, fmodf for the sheet waveform

static const char *TAG = "SPIRenderer";

// Comment/uncomment if you want to compile for XIAO or not
// #define IS_XIAO

////////////////////////////////////////////////////////////////
// Helper: Fast toggling of GPIO pins
////////////////////////////////////////////////////////////////
#ifndef IS_XIAO
static inline void fast_gpio_set(int pin)
{
  // For GPIO pin < 32 on ESP32-S3:
  GPIO.out_w1ts = (1U << pin);
}

static inline void fast_gpio_clear(int pin)
{
  // For GPIO pin < 32 on ESP32-S3:
  GPIO.out_w1tc = (1U << pin);
}
#endif

////////////////////////////////////////////////////////////////
// Set pixel/line/frame trigger pins
////////////////////////////////////////////////////////////////

void set_gpio_pins(int pixelTrigVal, int lineTrigVal, int frameTrigVal)
{
  uint32_t gpio_mask = ((1ULL << PIN_NUM_TRIG_PIXEL) |
                        (1ULL << PIN_NUM_TRIG_LINE) |
                        (1ULL << PIN_NUM_TRIG_FRAME));

  gpio_config_t io_conf;
  io_conf.intr_type = GPIO_INTR_DISABLE;
  io_conf.mode = GPIO_MODE_OUTPUT;
  io_conf.pin_bit_mask = gpio_mask;
  io_conf.pull_down_en = GPIO_PULLDOWN_DISABLE;
  io_conf.pull_up_en = GPIO_PULLUP_DISABLE;
  gpio_config(&io_conf);

#ifdef IS_XIAO
  if (pixelTrigVal)
  {
    gpio_set_level(PIN_NUM_TRIG_PIXEL, 1);
  }
  else
  {
    gpio_set_level(PIN_NUM_TRIG_PIXEL, 0);
  }

  if (lineTrigVal)
  {
    gpio_set_level(PIN_NUM_TRIG_LINE, 1);
  }
  else
  {
    gpio_set_level(PIN_NUM_TRIG_LINE, 0);
  }

  if (frameTrigVal)
  {
    gpio_set_level(PIN_NUM_TRIG_FRAME, 1);
  }
  else
  {
    gpio_set_level(PIN_NUM_TRIG_FRAME, 0);
  }
#else
  if (pixelTrigVal)
    GPIO.out_w1ts = (1ULL << PIN_NUM_TRIG_PIXEL);
  else
    GPIO.out_w1tc = (1ULL << PIN_NUM_TRIG_PIXEL);

  if (lineTrigVal)
    GPIO.out_w1ts = (1ULL << PIN_NUM_TRIG_LINE);
  else
    GPIO.out_w1tc = (1ULL << PIN_NUM_TRIG_LINE);

  if (frameTrigVal)
    GPIO.out_w1ts = (1ULL << PIN_NUM_TRIG_FRAME);
  else
    GPIO.out_w1tc = (1ULL << PIN_NUM_TRIG_FRAME);
#endif
}

////////////////////////////////////////////////////////////////
// Trigger camera for tPixelDwelltime microseconds
////////////////////////////////////////////////////////////////
void trigger_camera(int tPixelDwelltime, int triggerPin = PIN_NUM_TRIG_PIXEL)
{
#ifdef IS_XIAO
  gpio_set_level((gpio_num_t)triggerPin, 1);
  ets_delay_us(tPixelDwelltime);
  gpio_set_level((gpio_num_t)triggerPin, 0);
#else
  // On ESP32-S3, optionally do direct register toggling
  GPIO.out_w1ts = (1U << triggerPin); // set bit
  ets_delay_us(tPixelDwelltime);
  GPIO.out_w1tc = (1U << triggerPin); // clear bit
#endif
}

////////////////////////////////////////////////////////////////
// The only two functions that write the DAC. See the speed limits in
// SPIRenderer.h: sendCodes() clamps to +/-5 V and ramps any move that is too
// big or too fast; latchCodes() is the raw SPI write underneath it.
////////////////////////////////////////////////////////////////
void SPIRenderer::latchCodes(int x, int y)
{
  spi_transaction_t t1 = {};
  t1.length = 16;
  t1.flags = SPI_TRANS_USE_TXDATA;
  t1.tx_data[0] = (uint8_t)((GALVO_DAC_CMD_A << 4) | ((x >> 8) & 0x0F));
  t1.tx_data[1] = (x & 0xFF);

  spi_transaction_t t2 = {};
  t2.length = 16;
  t2.flags = SPI_TRANS_USE_TXDATA;
  t2.tx_data[0] = (uint8_t)((GALVO_DAC_CMD_B << 4) | ((y >> 8) & 0x0F));
  t2.tx_data[1] = (y & 0xFF);

  GPIO.out_w1tc = (1U << PIN_NUM_LDAC);  // hold LDAC low
  spi_device_polling_transmit(spi, &t1); // send X
  spi_device_polling_transmit(spi, &t2); // send Y
  GPIO.out_w1ts = (1U << PIN_NUM_LDAC);  // latch both channels

  lastX = x;
  lastY = y;
  lastWriteUs = esp_timer_get_time();
  dacWritten = true;
}

static inline int stepToward(int from, int to, int maxStep)
{
  int d = to - from;
  if (d > maxStep) d = maxStep;
  if (d < -maxStep) d = -maxStep;
  return from + d;
}

void SPIRenderer::sendCodes(int x, int y)
{
  x = galvoSafeCode(x);
  y = galvoSafeCode(y);

  // The very first word after power-up is the boot park: write it at once.
  if (!dacWritten)
  {
    latchCodes(x, y);
    return;
  }

  do
  {
    int nx = stepToward(lastX, x, GALVO_MAX_JUMP_CODES);
    int ny = stepToward(lastY, y, GALVO_MAX_JUMP_CODES);
    int dx = nx > lastX ? nx - lastX : lastX - nx;
    int dy = ny > lastY ? ny - lastY : lastY - ny;
    int move = dx > dy ? dx : dy;

    // Earliest time this move may happen without exceeding the slew rate.
    // Time already spent since the last write (dwell, triggers, SPI) counts,
    // so a sweep that is slow enough is never delayed.
    int64_t earliest = lastWriteUs + ((int64_t)move * 1000 + GALVO_MAX_SLEW_CODES_PER_MS - 1) / GALVO_MAX_SLEW_CODES_PER_MS;
    int64_t now = esp_timer_get_time();
    if (now < earliest)
      esp_rom_delay_us((uint32_t)(earliest - now));

    latchCodes(nx, ny);
  } while (lastX != x || lastY != y);
}

////////////////////////////////////////////////////////////////
// Light-sheet waveform (see SPIRenderer.h): position in -1..+1 at phase p
// (0..1) for a rounding r (0 = triangle, 1 = sine).
////////////////////////////////////////////////////////////////
static float sheetWave(float p, float r)
{
  const float PI_F = 3.14159265f;
  if (r < 0.0f) r = 0.0f;
  if (r > 1.0f) r = 1.0f;
  // Second half of the period runs the first half backwards.
  float s = (p < 0.5f) ? p : 1.0f - p;      // 0..0.5, -1 -> +1
  float tr = 0.5f * r;                       // duration of one turn
  float a = 0.5f * tr;                       // half a turn
  float v = sheetPeakSlope(r);
  if (tr <= 1e-6f)
    return -1.0f + v * s;                    // plain triangle
  float bend = v * tr / PI_F;                // distance covered in half a turn
  if (s < a)
    return -1.0f + bend * (1.0f - cosf(PI_F * s / tr));
  if (s > 0.5f - a)
    return 1.0f - bend * (1.0f - cosf(PI_F * (0.5f - s) / tr));
  return -1.0f + bend + v * (s - a);
}

void SPIRenderer::setSheet(int axis, int centre, int width, float hz, float round, int other)
{
  sheetAxis = axis ? 1 : 0;
  sheetCentre = centre;
  sheetWidth = width < 0 ? 0 : width;
  sheetRound = round;
  float fmax = sheetMaxHz(sheetWidth, round);
  sheetHz = (hz > fmax) ? fmax : (hz < 0.0f ? 0.0f : hz);
  sheetOther = other;
  sheetT0 = esp_timer_get_time();
  sheetPhase = 0.25f;  // start at the centre of the rising slope
}

void SPIRenderer::armSheetTrigger(int pulseUs)
{
  trigPulseUs = pulseUs;
}

void SPIRenderer::cancelSheetTrigger()
{
  trigPulseUs = 0;
  if (trigClearUs)
  {
    gpio_set_level((gpio_num_t)PIN_NUM_TRIG_FRAME, 0);
    trigClearUs = 0;
  }
}

// Called for every point of the sweep; never waits, so a pulse does not
// disturb the waveform.
void SPIRenderer::triggerTick(int64_t now, bool sweepStart)
{
  if (trigClearUs && now >= trigClearUs)
  {
    gpio_set_level((gpio_num_t)PIN_NUM_TRIG_FRAME, 0);
    trigClearUs = 0;
  }
  if (sweepStart && trigPulseUs && !trigClearUs)
  {
    gpio_set_level((gpio_num_t)PIN_NUM_TRIG_FRAME, 1);
    trigClearUs = now + trigPulseUs;
    trigPulseUs = 0;
  }
}

void SPIRenderer::sweepFor(uint32_t budgetUs)
{
  const int64_t start = esp_timer_get_time();
  const float half = 0.5f * sheetWidth;
  do
  {
    // Phase advances with the clock, so the frequency does not depend on how
    // long a point takes; a pause (serial, a slew delay) is caught up, not
    // stretched -- and the catch-up itself goes through sendCodes()' limits.
    int64_t now = esp_timer_get_time();
    sheetPhase += (float)(now - sheetT0) * 1e-6f * sheetHz;
    sheetT0 = now;
    bool wrapped = sheetPhase >= 1.0f;
    sheetPhase -= floorf(sheetPhase);
    int code = sheetCentre + (int)lroundf(half * sheetWave(sheetPhase, sheetRound));
    if (sheetAxis)
      sendCodes(sheetOther, code);
    else
      sendCodes(code, sheetOther);
    // Only now is the mirror told to be there: after a pause sendCodes()
    // has to ramp, and the time that takes counts as being late.
    int64_t done = esp_timer_get_time();
    float late = sheetPhase + (float)(done - now) * 1e-6f * sheetHz;
    triggerTick(done, wrapped && late < SHEET_TRIG_LATE_US * 1e-6f * sheetHz);
  } while (esp_timer_get_time() - start < (int64_t)budgetUs);
}

////////////////////////////////////////////////////////////////
// The SPIRenderer class
////////////////////////////////////////////////////////////////
SPIRenderer::SPIRenderer(int xmin, int xmax, int ymin, int ymax, int xoffset, int yoffset,
                         int stepx, int stepy, int tPixelDwelltime, int nFramesI, bool snake, bool sim,
                         bool enableTrigFrame, bool enableTrigLine, bool enableTrigPixel)
{
  // A step below 1 would never finish a line (and divides by zero below).
  if (stepx < 1) stepx = 1;
  if (stepy < 1) stepy = 1;

  // Avoid variable shadowing:
  this->tPixelDwelltime = tPixelDwelltime;

  // The number of steps in x and y
  nX = (xmax - xmin) / stepx;
  nY = (ymax - ymin) / stepy;

  X_MIN = xmin;
  X_MAX = xmax;
  Y_MIN = ymin;
  Y_MAX = ymax;
  X_OFFSET = xoffset;
  Y_OFFSET = yoffset;
  STEP_X = stepx;
  STEP_Y = stepy;
  nFrames = nFramesI;
  SNAKE = snake;
  SIM = sim;
  ENABLE_TRIG_FRAME = enableTrigFrame;
  ENABLE_TRIG_LINE = enableTrigLine;
  ENABLE_TRIG_PIXEL = enableTrigPixel;

  // Set up the laser pin
  gpio_set_direction((gpio_num_t)PIN_NUM_LASER, GPIO_MODE_OUTPUT);
  // Set up trigger pins
  gpio_set_direction((gpio_num_t)PIN_NUM_TRIG_PIXEL, GPIO_MODE_OUTPUT);
  gpio_set_direction((gpio_num_t)PIN_NUM_TRIG_FRAME, GPIO_MODE_OUTPUT);
  gpio_set_direction((gpio_num_t)PIN_NUM_TRIG_LINE, GPIO_MODE_OUTPUT);

  // Set up the LDAC output
  gpio_set_direction((gpio_num_t)PIN_NUM_LDAC, GPIO_MODE_OUTPUT);

  // The vendor firmware toggled LDAC here for 4 s as a "quick test". The DAC
  // is not yet written at this point, so the scanners sat at whatever the
  // MCP4822 powers up to for those 4 s -- on this inverted board that is the
  // high-voltage end. Removed: the DAC is parked at 0 V the moment the bus is
  // up (end of this constructor) and nothing may delay that.
  gpio_set_level((gpio_num_t)PIN_NUM_LDAC, 1);

  // SPI bus configuration
  // MCP4822-E/SN
  esp_err_t ret;
  spi_bus_config_t buscfg = {
      .mosi_io_num = PIN_NUM_SDI,
      .miso_io_num = PIN_NUM_MISO,
      .sclk_io_num = PIN_NUM_SCK,
      .quadwp_io_num = -1,
      .quadhd_io_num = -1,
      .max_transfer_sz = 4096};

  spi_device_interface_config_t devcfg = {
      .command_bits = 0,
      .address_bits = 0,
      .dummy_bits = 0,
      .mode = 0,
      // 20 MHz is the MCP4822's absolute maximum and leaves no margin for
      // trace capacitance or a 3.3 V drive into a 5 V-powered part. Each
      // transfer is only 16 bits, so 2 MHz costs ~7 us per pixel pair and
      // buys a lot of reliability.
      .clock_speed_hz = 2 * 1000 * 1000,
      .spics_io_num = PIN_NUM_CS,
      .flags = SPI_DEVICE_NO_DUMMY,
      .queue_size = 2,
  };

#ifdef IS_XIAO
  ret = spi_bus_initialize(SPI3_HOST, &buscfg, SPI_DMA_CH_AUTO);
  ESP_ERROR_CHECK(ret);

  ret = spi_bus_add_device(SPI3_HOST, &devcfg, &spi);
  ESP_ERROR_CHECK(ret);
#else
  ret = spi_bus_initialize(HSPI_HOST, &buscfg, 1);
  ESP_ERROR_CHECK(ret);

  ret = spi_bus_add_device(HSPI_HOST, &devcfg, &spi);
  ESP_ERROR_CHECK(ret);
#endif

  // If you want chip-select forced low all the time (not typically recommended),
  // you can do:
  gpio_set_level((gpio_num_t)PIN_NUM_CS, 0);


  // First DAC words after power-up: both scanners to 0 V.
  setSinglePosition(GALVO_CODE_ZERO_V, GALVO_CODE_ZERO_V);

  // Logging only after the park: with no host attached the USB-Serial/JTAG
  // console can hold a printf for a while, and nothing may delay the 0 V.
  printf("SPI Bus init ret = %s\n", esp_err_to_name(ret));
  printf("Setting up renderer with parameters: X[%d,%d] Y[%d,%d] OFF[%d,%d] STEP[%d,%d] dwell:%d frames:%d SNAKE:%d SIM:%d TRIG[F:%d L:%d P:%d]\n",
         xmin, xmax, ymin, ymax, xoffset, yoffset, stepx, stepy, tPixelDwelltime, nFrames, snake, sim,
         enableTrigFrame, enableTrigLine, enableTrigPixel);
}

void SPIRenderer::setParameters(int xmin, int xmax, int ymin, int ymax, int xoffset, int yoffset,
                                int stepx, int stepy, int tPixelDwelltime, int nFramesI, bool snake, bool sim,
                                bool enableTrigFrame, bool enableTrigLine, bool enableTrigPixel)
{
  // A step below 1 would never finish a line (and divides by zero below).
  if (stepx < 1) stepx = 1;
  if (stepy < 1) stepy = 1;

  // Again, fix shadowing
  this->tPixelDwelltime = tPixelDwelltime;

  nX = (xmax - xmin) / stepx;
  nY = (ymax - ymin) / stepy;
  X_MIN = xmin;
  X_MAX = xmax;
  Y_MIN = ymin;
  Y_MAX = ymax;
  X_OFFSET = xoffset;
  Y_OFFSET = yoffset;
  STEP_X = stepx;
  STEP_Y = stepy;
  nFrames = nFramesI;
  SNAKE = snake;
  SIM = sim;
  ENABLE_TRIG_FRAME = enableTrigFrame;
  ENABLE_TRIG_LINE = enableTrigLine;
  ENABLE_TRIG_PIXEL = enableTrigPixel;

  printf("Setting parameters: X[%d,%d] Y[%d,%d] OFF[%d,%d] STEP[%d,%d] dwell:%d frames:%d SNAKE:%d SIM:%d TRIG[F:%d L:%d P:%d]\n",
         xmin, xmax, ymin, ymax, xoffset, yoffset, stepx, stepy, tPixelDwelltime, nFrames, snake, sim,
         enableTrigFrame, enableTrigLine, enableTrigPixel);
}

////////////////////////////////////////////////////////////////
// Fast GPIO helpers
////////////////////////////////////////////////////////////////
static inline void fast_set(int pin) { GPIO.out_w1ts = (1U << pin); }
static inline void fast_clear(int pin) { GPIO.out_w1tc = (1U << pin); }

static inline void trigger_pulse(int pin, int pulse_us)
{
  fast_set(pin);
  esp_rom_delay_us(pulse_us);
  fast_clear(pin);
}

/*
void SPIRenderer::drawFrame()
{
  ESP_LOGD(TAG, "Drawing frame %d / %d", currentFrame + 1, nFrames);

  // ---- FRAME CLOCK ----
  if (ENABLE_TRIG_FRAME)
    trigger_pulse(PIN_NUM_TRIG_FRAME, 0); // short pulse

  // Optional SIM Y offset
  int simYOffset = (SIM && nFrames > 0) ? (STEP_Y * currentFrame) / nFrames : 0;
  int lineNumber = 0;

  for (int dacX = X_MIN; dacX <= X_MAX; dacX += STEP_X)
  {
    // ---- LINE CLOCK ----
    if (ENABLE_TRIG_LINE)
      trigger_pulse(PIN_NUM_TRIG_LINE, 0); // one pulse per line

    // Determine Y scan direction for snake pattern
    int yStart, yEnd, yStep;
    if ((SNAKE || SIM) && (lineNumber % 2 == 1))
    {
      yStart = Y_MAX;
      yEnd = Y_MIN;
      yStep = -STEP_Y;
    }
    else
    {
      yStart = Y_MIN;
      yEnd = Y_MAX;
      yStep = STEP_Y;
    }

    for (int dacY = yStart; (yStep > 0) ? (dacY <= yEnd) : (dacY >= yEnd); dacY += yStep)
    {
      // Apply offsets
      int dacXw = dacX + X_OFFSET;
      int dacYw = dacY + Y_OFFSET + simYOffset;
      dacXw = (dacXw < 0) ? 0 : ((dacXw > 4095) ? 4095 : dacXw);
      dacYw = (dacYw < 0) ? 0 : ((dacYw > 4095) ? 4095 : dacYw);

      // SPI transaction setup
      spi_transaction_t t1 = {};
      t1.length = 16;
      t1.flags = SPI_TRANS_USE_TXDATA;
      t1.tx_data[0] = (0b00110000 | ((galvoSafeCode(dacXw) >> 8) & 0x0F));
      t1.tx_data[1] = (galvoSafeCode(dacXw) & 0xFF);

      spi_transaction_t t2 = {};
      t2.length = 16;
      t2.flags = SPI_TRANS_USE_TXDATA;
      t2.tx_data[0] = (0b10110000 | ((galvoSafeCode(dacYw) >> 8) & 0x0F));
      t2.tx_data[1] = (galvoSafeCode(dacYw) & 0xFF);

      // Update DAC
      fast_clear(PIN_NUM_LDAC);
      spi_device_polling_transmit(spi, &t1);
      spi_device_polling_transmit(spi, &t2);
      fast_set(PIN_NUM_LDAC);

      // ---- PIXEL CLOCK ----
      if (ENABLE_TRIG_PIXEL)
        trigger_pulse(PIN_NUM_TRIG_PIXEL, tPixelDwelltime);
    }

    lineNumber++;
  }

  currentFrame++;
  if (currentFrame >= nFrames)
    currentFrame = 0;
}
    */

int clamp(int &value, int minVal, int maxVal)
{
  if (value < minVal)
    value = minVal;
  if (value > maxVal)
    value = maxVal;
  return value;
}

void SPIRenderer::drawFrame()
{
  ESP_LOGD(TAG, "Drawing frame %d / %d", currentFrame + 1, nFrames);

  // Compute SIM offset
  int simYOffset = (SIM && nFrames > 0) ? (STEP_Y * currentFrame) / nFrames : 0;

  // Bitmasks for atomic trigger control
  const uint32_t PIXEL_BIT = (1U << PIN_NUM_TRIG_PIXEL);
  const uint32_t LINE_BIT = (1U << PIN_NUM_TRIG_LINE);
  const uint32_t FRAME_BIT = (1U << PIN_NUM_TRIG_FRAME);

  // ----------------------------------------------------------------------
  // FRAME PULSE (once at start of frame)
  // ----------------------------------------------------------------------
  if (ENABLE_TRIG_FRAME)
  {
    GPIO.out_w1ts = FRAME_BIT; // all bits HIGH simultaneously
    esp_rom_delay_us(5);       // short 5 µs pulse
    GPIO.out_w1tc = FRAME_BIT; // all bits LOW simultaneously
  }

  int lineNumber = 0;

  // ----------------------------------------------------------------------
  // X-loop: iterate over lines
  // ----------------------------------------------------------------------
  for (int dacX = X_MIN; dacX <= X_MAX; dacX += STEP_X)
  {
    // LINE pulse at start of each row
    if (ENABLE_TRIG_LINE)
    {
      GPIO.out_w1ts = LINE_BIT;
      esp_rom_delay_us(5);
      GPIO.out_w1tc = LINE_BIT;
    }

    // Determine Y scanning direction
    int yStart, yEnd, yStep;
    if ((SNAKE || SIM) && (lineNumber % 2 == 1))
    {
      yStart = Y_MAX;
      yEnd = Y_MIN;
      yStep = -STEP_Y;
    }
    else
    {
      yStart = Y_MIN;
      yEnd = Y_MAX;
      yStep = STEP_Y;
    }

    // ------------------------------------------------------------------
    // Y-loop: pixels in this line
    // ------------------------------------------------------------------
    for (int dacY = yStart; (yStep > 0) ? (dacY <= yEnd) : (dacY >= yEnd); dacY += yStep)
    {
      // Compute DAC positions
      int dacXw = dacX + X_OFFSET; // clamp(dacX + X_OFFSET, 0, 4095);
      int dacYw = dacY + Y_OFFSET; // clamp(dacY + Y_OFFSET + simYOffset, 0, 4095);

      // Update DACs (speed-limited, see SPIRenderer.h)
      sendCodes(dacXw, dacYw);

      // --------------------------------------------------------------
      // PIXEL PULSE — synchronous, stable, and jitter-free
      // --------------------------------------------------------------
      if (ENABLE_TRIG_PIXEL)
      {
        // combine bits that should toggle together
        uint32_t mask_on = PIXEL_BIT; // only pixel goes high per dwell
        uint32_t mask_off = PIXEL_BIT;

        // atomic HIGH + dwell + atomic LOW
        GPIO.out_w1ts = mask_on;
        esp_rom_delay_us(tPixelDwelltime);
        GPIO.out_w1tc = mask_off;
      }
    }
    if(0){
    // invert Y direction for snake pattern
    yStart = yEnd;
    if ((SNAKE || SIM) && (lineNumber % 2 == 1))
    {
      yStart = Y_MIN;
      yEnd = Y_MAX;
      yStep = STEP_Y;
    }
    else
    {
      yStart = Y_MAX;
      yEnd = Y_MIN;
      yStep = -STEP_Y;
    }

    for (int dacY = yStart; (yStep > 0) ? (dacY <= yEnd) : (dacY >= yEnd); dacY += yStep)
    {
      // Compute DAC positions
      int dacYw = dacY + Y_OFFSET; // clamp(dacY + Y_OFFSET + simYOffset, 0, 4095);


      sendCodes(lastX, dacYw);

      // add a little delay to allow settling
      esp_rom_delay_us(tPixelDwelltime);

      // --------------------------------------------------------------
      // PIXEL PULSE — synchronous, stable, and jitter-free
      // --------------------------------------------------------------
      if (ENABLE_TRIG_PIXEL)
      {
        // combine bits that should toggle together
        uint32_t mask_on = PIXEL_BIT; // only pixel goes high per dwell
        uint32_t mask_off = PIXEL_BIT;

        // atomic HIGH + dwell + atomic LOW
        GPIO.out_w1ts = mask_on;
        esp_rom_delay_us(tPixelDwelltime);
        GPIO.out_w1tc = mask_off;
      }

    }
}
    lineNumber++;
  }

  // frame complete
  currentFrame++;
  if (currentFrame >= nFrames)
    currentFrame = 0;
}

void SPIRenderer::drawFrame_()
{
  printf("Drawing frame %d\n", currentFrame + 1);

  // Set frame trigger if enabled
  if (ENABLE_TRIG_FRAME)
  {
    GPIO.out_w1ts = (1U << PIN_NUM_TRIG_FRAME);
  }
  if (ENABLE_TRIG_LINE)
  {
    GPIO.out_w1ts = (1U << PIN_NUM_TRIG_LINE);
  }
  if (ENABLE_TRIG_PIXEL)
  {
    GPIO.out_w1ts = (1U << PIN_NUM_TRIG_PIXEL);
  }

  // add a small delay to ensure the frame start is registered
  ets_delay_us(1);

  // Calculate SIM mode Y offset for this frame
  // In SIM mode, shift pattern vertically by STEP_Y/nFrames per frame
  int simYOffset = 0;
  if (SIM && nFrames > 0)
  {
    // Calculate fractional offset: (STEP_Y / nFrames) * currentFrame
    simYOffset = (STEP_Y * currentFrame) / nFrames;
  }

  // Track line number for snake pattern
  int lineNumber = 0;
  printf("Running FRAME with parameters: X[%d,%d] Y[%d,%d] OFF[%d,%d] STEP[%d,%d] dwell:%d frames:%d SNAKE:%d SIM:%d TRIG[F:%d L:%d P:%d]\n",
         X_MIN, X_MAX, Y_MIN, Y_MAX, X_OFFSET, Y_OFFSET, STEP_X, STEP_Y, tPixelDwelltime, nFrames, SNAKE, SIM,
         ENABLE_TRIG_FRAME, ENABLE_TRIG_LINE, ENABLE_TRIG_PIXEL);
  // Loop over X
  for (int dacX = X_MIN; dacX <= X_MAX; dacX += STEP_X)
  {
    // Determine Y scanning direction based on SNAKE or SIM mode
    int yStart, yEnd, yStep;
    if ((SNAKE || SIM) && (lineNumber % 2 == 1))
    {
      // Odd lines: scan from Y_MAX to Y_MIN (reverse)
      yStart = Y_MAX;
      yEnd = Y_MIN;
      yStep = -STEP_Y;
    }
    else
    {
      // Even lines (or non-snake/SIM mode): scan from Y_MIN to Y_MAX (forward)
      yStart = Y_MIN;
      yEnd = Y_MAX;
      yStep = STEP_Y;
    }

    // Loop over Y with direction determined above
    for (int dacY = yStart;
         (yStep > 0) ? (dacY <= yEnd) : (dacY >= yEnd);
         dacY += yStep)
    {
      // Clear triggers if enabled
      if (ENABLE_TRIG_PIXEL)
      {
        GPIO.out_w1tc = (1U << PIN_NUM_TRIG_PIXEL);
      }
      if (ENABLE_TRIG_LINE)
      {
        GPIO.out_w1tc = (1U << PIN_NUM_TRIG_LINE);
      }
      if (ENABLE_TRIG_FRAME)
      {
        GPIO.out_w1tc = (1U << PIN_NUM_TRIG_FRAME);
      }

      // Apply offsets to DAC values
      int dacXWithOffset = dacX + X_OFFSET;
      int dacYWithOffset = dacY + Y_OFFSET + simYOffset; // Add SIM offset

      // Clamp to valid DAC range (0-4095 for 12-bit DAC)
      dacXWithOffset = (dacXWithOffset < 0) ? 0 : ((dacXWithOffset > 4095) ? 4095 : dacXWithOffset);
      dacYWithOffset = (dacYWithOffset < 0) ? 0 : ((dacYWithOffset > 4095) ? 4095 : dacYWithOffset);
      // move to first pixel prior to triggering and pause for a bit, but not in snake/sim mode

      sendCodes(dacXWithOffset, dacYWithOffset);

      // Optionally set a trigger directly for the pixel
      if (ENABLE_TRIG_PIXEL)
      {
        GPIO.out_w1ts = (1U << PIN_NUM_TRIG_PIXEL);
      }
      // Delay if needed:
      ets_delay_us(tPixelDwelltime);

      // Clear pixel trigger again
      /*
      if (ENABLE_TRIG_PIXEL) {
          GPIO.out_w1tc = (1U << PIN_NUM_TRIG_PIXEL);
      }
          */
    }

    // Optionally set line trigger here
    if (ENABLE_TRIG_LINE)
    {
      GPIO.out_w1ts = (1U << PIN_NUM_TRIG_LINE);
    }
    // Possibly delay
    ets_delay_us(5);

    /*
    // Clear line trigger
    if (ENABLE_TRIG_LINE)
    {
      GPIO.out_w1tc = (1U << PIN_NUM_TRIG_LINE);
    }


    // Possibly delay
    ets_delay_us(5);
*/
    // move scanner back to origin Y position in a sawtooth to be at the correct pixel location in the next line prior to triggering
    // Loop over Y with direction determined above
    for (int dacY = yEnd;
         dacY >= yStart;
         dacY -= yStep)
    {
      if (dacY == yEnd)
        printf("Returning to Y=%d\n", dacY);
      // Clear triggers if enabled
      if (ENABLE_TRIG_PIXEL)
      {
        GPIO.out_w1tc = (1U << PIN_NUM_TRIG_PIXEL);
      }
      if (ENABLE_TRIG_LINE)
      {
        GPIO.out_w1tc = (1U << PIN_NUM_TRIG_LINE);
      }
      if (ENABLE_TRIG_FRAME)
      {
        GPIO.out_w1tc = (1U << PIN_NUM_TRIG_FRAME);
      }

      // Apply offsets to DAC values
      int dacXWithOffset = dacX + X_OFFSET;
      int dacYWithOffset = dacY + Y_OFFSET + simYOffset; // Add SIM offset

      // Clamp to valid DAC range (0-4095 for 12-bit DAC)
      dacXWithOffset = (dacXWithOffset < 0) ? 0 : ((dacXWithOffset > 4095) ? 4095 : dacXWithOffset);
      dacYWithOffset = (dacYWithOffset < 0) ? 0 : ((dacYWithOffset > 4095) ? 4095 : dacYWithOffset);
      // move to first pixel prior to triggering and pause for a bit, but not in snake/sim mode

      sendCodes(lastX, dacYWithOffset);

      // Optionally set a trigger directly for the pixel
      if (ENABLE_TRIG_PIXEL)
      {
        GPIO.out_w1ts = (1U << PIN_NUM_TRIG_PIXEL);
      }
      // Delay if needed:
      ets_delay_us(tPixelDwelltime);

      // Clear pixel trigger again

      if (ENABLE_TRIG_PIXEL)
      {
        GPIO.out_w1tc = (1U << PIN_NUM_TRIG_PIXEL);
      }
    }

    // Increment line number for snake pattern tracking
    lineNumber++;
  }
  // End of frame: clear triggers
  if (ENABLE_TRIG_PIXEL)
  {
    GPIO.out_w1tc = (1U << PIN_NUM_TRIG_PIXEL);
  }
  if (ENABLE_TRIG_LINE)
  {
    GPIO.out_w1tc = (1U << PIN_NUM_TRIG_LINE);
  }
  if (ENABLE_TRIG_FRAME)
  {
    GPIO.out_w1tc = (1U << PIN_NUM_TRIG_FRAME);
  }

  // Increment frame counter
  currentFrame++;
  if (currentFrame >= nFrames)
  {
    currentFrame = 0; // Loop back to frame 0
  }
}

////////////////////////////////////////////////////////////////
// Start rendering - renders one frame
////////////////////////////////////////////////////////////////
void SPIRenderer::start()
{
  drawFrame();
}

////////////////////////////////////////////////////////////////
// Set galvos to a stationary position (SINGLE mode)
////////////////////////////////////////////////////////////////
void SPIRenderer::setSinglePosition(int xpos, int ypos)
{
  // Clamp to what the scanner may receive (+/-5 V), so the log shows the
  // value actually written.
  xpos = galvoSafeCode(xpos);
  ypos = galvoSafeCode(ypos);

  sendCodes(xpos, ypos);

  printf("Set single position: X=%d, Y=%d\n", xpos, ypos);
}

/*
void SPIRenderer::draw()
{
  // Outer loop: frames
  for (int iFrame = 0; iFrame < nFrames; iFrame++)
  {
    printf("Drawing frame %d of %d\n", iFrame + 1, nFrames);
    printf("X_MIN %d, X_MAX %d, Y_MIN %d, Y_MAX %d, STEP %d\n",
           X_MIN, X_MAX, Y_MIN, Y_MAX, STEP);

    // Example: set all triggers high at the start of a frame
    // pixelTrigVal, lineTrigVal, frameTrigVal
    set_gpio_pins(1, 1, 1);

    // Loop over X
    for (int dacX = X_MIN; dacX <= X_MAX; dacX += STEP)
    {

      // Loop over Y
      for (int dacY = Y_MIN; dacY <= Y_MAX; dacY += STEP)
      {
        set_gpio_pins(0, 0, 0);

        //ESP_LOGI(TAG, "Drawing pixel at %d %d", dacX, dacY);

        // SPI transaction for channel A (X-axis)
        spi_transaction_t t1 = {};
        t1.length = 16; // 16 bits
        t1.flags = SPI_TRANS_USE_TXDATA;
        t1.tx_data[0] = (0b00110000 | ((galvoSafeCode(dacX) >> 8) & 0x0F)); // Bit 5 = 1 (Gain = 1)
        t1.tx_data[1] = (galvoSafeCode(dacX) & 0xFF);

        // SPI transaction for channel B (Y-axis)
        spi_transaction_t t2 = {};
        t2.length = 16;
        t2.flags = SPI_TRANS_USE_TXDATA;
        t2.tx_data[0] = (0b10110000 | ((galvoSafeCode(dacY) >> 8) & 0x0F)); // Bit 5 = 1 (Gain = 1)
        t2.tx_data[1] = (galvoSafeCode(dacY) & 0xFF);

        // Latch the DAC
        gpio_set_level((gpio_num_t)PIN_NUM_LDAC, 0);
        gpio_set_level((gpio_num_t)PIN_NUM_LDAC, 1);

        gpio_set_level((gpio_num_t)PIN_NUM_LDAC, 0); // Hold LDAC low
        spi_device_polling_transmit(spi, &t1);       // Send X value
        spi_device_polling_transmit(spi, &t2);       // Send Y value
        gpio_set_level((gpio_num_t)PIN_NUM_LDAC, 1); // Latch both channels

        // Trigger the camera for each pixel
        // trigger_camera(this->tPixelDwelltime, PIN_NUM_TRIG_PIXEL);

        // Possibly clear certain triggers
        set_gpio_pins(1, 0, 0);
      }
      // Possibly clear certain triggers
      set_gpio_pins(1, 1, 0);
    }
    // End of frame
    set_gpio_pins(0, 0, 0);
  }
}
  */

////////////////////////////////////////////////////////////////
// Point cloud methods
////////////////////////////////////////////////////////////////

void SPIRenderer::clearPointCloud()
{
  pointCloudX.clear();
  pointCloudY.clear();
  pointCloudIndex = 0;
  ESP_LOGI(TAG, "Point cloud cleared");
}

void SPIRenderer::addPoint(uint16_t x, uint16_t y)
{
  // Clamp to valid DAC range
  if (x > 4095) x = 4095;
  if (y > 4095) y = 4095;

  pointCloudX.push_back(x);
  pointCloudY.push_back(y);
  ESP_LOGD(TAG, "Added point: (%d, %d), total points: %d", x, y, pointCloudX.size());
}

void SPIRenderer::setPointCloud(const std::vector<uint16_t>& xCoords, const std::vector<uint16_t>& yCoords)
{
  if (xCoords.size() != yCoords.size()) {
    ESP_LOGE(TAG, "Point cloud X and Y coordinate arrays must be same size");
    return;
  }

  pointCloudX = xCoords;
  pointCloudY = yCoords;
  pointCloudIndex = 0;

  ESP_LOGI(TAG, "Point cloud set with %d points", pointCloudX.size());
}

void SPIRenderer::renderPointCloud()
{
  if (pointCloudX.empty()) {
    ESP_LOGW(TAG, "Point cloud is empty, nothing to render");
    return;
  }

  ESP_LOGI(TAG, "Rendering point cloud with %d points", pointCloudX.size());

  // Frame trigger
  if (ENABLE_TRIG_FRAME) {
    gpio_set_level((gpio_num_t)PIN_NUM_TRIG_FRAME, 1);
  }

  // Iterate through all points in the cloud
  for (size_t i = 0; i < pointCloudX.size(); i++) {
    uint16_t dacX = pointCloudX[i];
    uint16_t dacY = pointCloudY[i];

    // Apply offsets and clamp
    int dacXWithOffset = dacX + X_OFFSET;
    int dacYWithOffset = dacY + Y_OFFSET;
    dacXWithOffset = (dacXWithOffset < 0) ? 0 : ((dacXWithOffset > 4095) ? 4095 : dacXWithOffset);
    dacYWithOffset = (dacYWithOffset < 0) ? 0 : ((dacYWithOffset > 4095) ? 4095 : dacYWithOffset);

    sendCodes(dacXWithOffset, dacYWithOffset);

    // Pixel trigger
    if (ENABLE_TRIG_PIXEL) {
      gpio_set_level((gpio_num_t)PIN_NUM_TRIG_PIXEL, 1);
      if (tPixelDwelltime > 0) {
        esp_rom_delay_us(tPixelDwelltime);
      }
      gpio_set_level((gpio_num_t)PIN_NUM_TRIG_PIXEL, 0);
    } else if (tPixelDwelltime > 0) {
      esp_rom_delay_us(tPixelDwelltime);
    }
  }

  // Clear frame trigger
  if (ENABLE_TRIG_FRAME) {
    gpio_set_level((gpio_num_t)PIN_NUM_TRIG_FRAME, 0);
  }

  ESP_LOGI(TAG, "Point cloud rendering complete");
}
