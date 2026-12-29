#define IS_XIAO 1
#include <esp_attr.h>
#include <vector>

// LSFT note: the two branches permute SCK/SDI/CS across the same D8/D9/D10
// pads. Both were tried on this rig and both stayed silent, so the pin map
// is probably not the fault -- back on the vendor default for this board.
// If the galvo still does not move once the analog rails are confirmed,
// comment this out to fall through to the plain IS_XIAO mapping.
#define IS_XIAO_UC2GALVOBOARD 1
#ifdef IS_XIAO_UC2GALVOBOARD
#define PIN_NUM_MISO -1
/*
constexpr int PIN_DAC_SDI      = D10; // GPIO9  SPI SDI (MOSI)
*/
#define PIN_NUM_SCK GPIO_NUM_7        // D9
#define PIN_NUM_SDI GPIO_NUM_9          // D8
#define PIN_NUM_CS GPIO_NUM_8        // D10
#define PIN_NUM_LDAC GPIO_NUM_6      // D7
#define PIN_NUM_LASER GPIO_NUM_43     //
#define PIN_NUM_TRIG_PIXEL GPIO_NUM_2 // D1
#define PIN_NUM_TRIG_LINE GPIO_NUM_3  // D2
#define PIN_NUM_TRIG_FRAME GPIO_NUM_4 // D3
#elif IS_XIAO
/*
D0: 1
D1: 2
D2: 3
D3: 4
D4: 5
D5: 6
D6: 43
D7: 44
D8: 7
D9: 8
D10: 9
*/
#define PIN_NUM_MISO -1
#define PIN_NUM_SCK GPIO_NUM_8        // D9
#define PIN_NUM_SDI GPIO_NUM_7        // D8
#define PIN_NUM_CS GPIO_NUM_9         // D10
#define PIN_NUM_LDAC GPIO_NUM_6      // D7
#define PIN_NUM_LASER GPIO_NUM_43     //
#define PIN_NUM_TRIG_PIXEL GPIO_NUM_2 // D1
#define PIN_NUM_TRIG_LINE GPIO_NUM_3  // D2
#define PIN_NUM_TRIG_FRAME GPIO_NUM_4 // D3

#else
static const char *TAG = "Renderer";
#define PIN_NUM_MISO -1
#define PIN_NUM_SCK GPIO_NUM_14
#define PIN_NUM_SDI GPIO_NUM_12   // 26
#define PIN_NUM_CS GPIO_NUM_13    // 27
#define PIN_NUM_LDAC GPIO_NUM_27  // GPIO_NUM_33
#define PIN_NUM_LASER GPIO_NUM_26 //
#define PIN_NUM_TRIG_PIXEL GPIO_NUM_23
#define PIN_NUM_TRIG_LINE GPIO_NUM_22x
#define PIN_NUM_TRIG_FRAME GPIO_NUM_21

#endif


// ---------------------------------------------------------------------------
// Galvo safety limits -- the one place the firmware knows what the scanner
// may receive. Mirror of napari_lsft/_devices/galvo.py; re-measure both if the board
// is swapped (tools/galvo/galvoctl.py fit).
//
// The output stage (upstream KICAD/, LM324) is a difference amplifier of
// about 4 between a 2.048 V reference (ADR5040) and the DAC:
//     V = 4 * (2.048 V - V_dac)
// The MCP4822 runs at gain 2x (GA bit 0), so V_dac spans 0..4.096 V and the
// output is BIPOLAR, ~+8.15 V .. -8.25 V:
//     V = 8.147 V - 4.0054 mV * code        (predicted from the gain-1x fit;
//                                            measured 2026-12-17: 0 V at 2031,
//                                            +5 V at 780, -5 V at 3282 --
//                                            PINOUT.md)
//   code  786 -> +5 V   (the driver's rated input: +/-5 V, 40K-HT)
//   code 2034 ->  0 V   (rest, no holding current)
//   code 3282 -> -5 V
//   codes outside 786..3282 exceed the driver's input -- never written.
// Until 2026-12 the DAC ran at gain 1x (0b0011/0b1011): unipolar, 0 V at
// code 4068, +5 V at 1571. Codes from that era must not reach this firmware:
// 4068 would now be -8.1 V. Commands outside the window are therefore
// rejected (main.cpp), and galvoSafeCode() clamps every word as the last line.
// ---------------------------------------------------------------------------
#define GALVO_DAC_CMD_A 0b0001  // channel A, gain 2x, active
#define GALVO_DAC_CMD_B 0b1001  // channel B, gain 2x, active
#define GALVO_CODE_ZERO_V 2034
#define GALVO_CODE_POS_5V 786
#define GALVO_CODE_NEG_5V 3282

static inline bool galvoCodeInWindow(int code)
{
  return code >= GALVO_CODE_POS_5V && code <= GALVO_CODE_NEG_5V;
}

static inline int galvoSafeCode(int code)
{
  if (code < GALVO_CODE_POS_5V) return GALVO_CODE_POS_5V;
  if (code > GALVO_CODE_NEG_5V) return GALVO_CODE_NEG_5V;
  return code;
}

// ---------------------------------------------------------------------------
// Speed limits. The voltage limit above stops a scanner being driven past its
// rated input; it does nothing about *how fast* the input changes. A wide
// sweep with a big step and no dwell is a near-square wave at full deflection
// -- every value legal, the coil and driver overheating.
// So every DAC word also goes through SPIRenderer::sendCodes(), which never
//   * moves either axis by more than GALVO_MAX_JUMP_CODES in one write
//     (larger moves -- line flyback, frame wrap, a new hold position, a point
//     cloud -- are ramped through intermediate codes), nor
//   * moves faster than GALVO_MAX_SLEW_CODES_PER_MS.
// At 4 mV per code: 32 codes = 0.13 V, 250 codes/ms = 1 V/ms. A 0..5 V move
// takes at least 5 ms, the full +/-5 V at least 10 ms. With the factory
// scaling (+/-5 V = +/-20 deg optical) 1 V/ms is ~4 deg/ms -- conservative
// for a 40 Kpps scanner (small-step response <= 0.5 ms); the datasheet gives
// no large-signal bandwidth. Raise only against a temperature run
// (drivers: 1 A mean; galvos: 45 degC).
// Mirror of napari_lsft/_devices/galvo.py (GALVO_MAX_JUMP_CODES, ...).
// ---------------------------------------------------------------------------
#define GALVO_MAX_JUMP_CODES 32          // ~0.13 V
#define GALVO_MAX_SLEW_CODES_PER_MS 250  // ~1 V/ms

// ---------------------------------------------------------------------------
// Light-sheet sweep (/sheet_act). One axis sweeps, the other holds still. The
// waveform is computed from the clock, not stepped point by point, so the
// frequency is exact and independent of how fast the loop runs (~25 us a
// point at the 2 MHz SPI clock).
//
// Shape is one parameter, ROUND, the fraction of each period spent turning
// round, with a cosine velocity profile in the turns and constant velocity
// between them:
//   ROUND 0   -> triangle: uniform illumination, sharp reversals
//   ROUND 1   -> sine: gentlest on the scanner, ends of the sheet brighter
//   between   -> rounded triangle: uniform over the straight part
// Peak slope, in units of the half-width per period:
//   V = 2 / (0.5 - (ROUND/2) * (1 - 2/pi))      (4 for a triangle, 2*pi for a sine)
// so the slew limit caps the frequency at
//   f_max = GALVO_MAX_SLEW_CODES_PER_MS * 1000 / (V * WIDTH / 2)
// and /sheet_act lowers a faster request to f_max rather than let sendCodes()
// distort the waveform. Mirror of napari_lsft/_devices/galvo.py (sheet_peak_slope).
// ---------------------------------------------------------------------------
static inline float sheetPeakSlope(float round)
{
  if (round < 0.0f) round = 0.0f;
  if (round > 1.0f) round = 1.0f;
  const float k = 1.0f - 2.0f / 3.14159265f;
  return 2.0f / (0.5f - 0.5f * round * k);
}

static inline float sheetMaxHz(int width, float round)
{
  if (width <= 0) return 0.0f;
  return GALVO_MAX_SLEW_CODES_PER_MS * 1000.0f / (sheetPeakSlope(round) * width * 0.5f);
}

// ---------------------------------------------------------------------------
// Camera trigger in light-sheet mode (/trig_act): one pulse on the FRAME
// output at the start of the next sweep (phase 0, one end of the sheet), then
// nothing until the next request. A sweep start seen later than
// SHEET_TRIG_LATE_US -- serial was being handled -- is skipped for the next
// one, so the pulse always marks the same point of the sweep.
// ---------------------------------------------------------------------------
#define SHEET_TRIG_LATE_US 200

typedef struct spi_device_t *spi_device_handle_t; ///< Handle for a device on a SPI bus

class SPIRenderer
{
private:
  spi_device_handle_t spi;
  // Last codes latched into the DAC, and when -- the state of the speed limit.
  int lastX = GALVO_CODE_ZERO_V;
  int lastY = GALVO_CODE_ZERO_V;
  int64_t lastWriteUs = 0;
  bool dacWritten = false;  // first word after boot is written as is
  void  latchCodes(int x, int y);
  void  sendCodes(int x, int y);
  void  drawFrame();
  void  drawFrame_();
  int nX;
  int nY;
  int tPixelDwelltime;
  int X_MIN = 0;
  int X_MAX = 2048;
  int Y_MIN = 0;
  int Y_MAX = 2048;
  int X_OFFSET = 0;
  int Y_OFFSET = 0;
  int STEP_X = 64;
  int STEP_Y = 64;
  int nFrames = 1;
  int currentFrame = 0;  // Track current frame for continuous operation
  bool SNAKE = false; // Snake scanning pattern
  bool SIM = false;   // Structured illumination mode
  bool ENABLE_TRIG_FRAME = true;
  bool ENABLE_TRIG_LINE = true;
  bool ENABLE_TRIG_PIXEL = true;
  
  // Light-sheet sweep state (setSheet / sweepFor)
  int sheetAxis = 1;
  int sheetCentre = GALVO_CODE_ZERO_V;
  int sheetWidth = 0;
  float sheetHz = 0.0f;
  float sheetRound = 0.0f;
  int sheetOther = GALVO_CODE_ZERO_V;
  int64_t sheetT0 = 0;
  float sheetPhase = 0.25f;
  int trigPulseUs = 0;       // armed: length of the pulse to send, 0 = idle
  int64_t trigClearUs = 0;   // pulse running: when to end it, 0 = none
  void  triggerTick(int64_t now, bool sweepStart);

  // Point cloud mode
  std::vector<uint16_t> pointCloudX;
  std::vector<uint16_t> pointCloudY;
  int pointCloudIndex = 0;

public:
  SPIRenderer(int xmin, int xmax, int ymin, int ymax, int xoffset, int yoffset, 
              int stepx, int stepy, int tPixelDwelltime, int nFramesI, bool snake = false, bool sim = false,
              bool enableTrigFrame = true, bool enableTrigLine = true, bool enableTrigPixel = true);
  void start();  // Renders one frame and returns
  void setParameters(int xmin, int xmax, int ymin, int ymax, int xoffset, int yoffset,
                     int stepx, int stepy, int tPixelDwelltime, int nFramesI, bool snake = false, bool sim = false,
                     bool enableTrigFrame = true, bool enableTrigLine = true, bool enableTrigPixel = true);
  void setSinglePosition(int xpos, int ypos);  // Set galvos to a stationary position

  // Light sheet: sweep one axis (axis 0 = X, 1 = Y) about centre with the
  // given full width in codes, frequency and shape; the other axis holds
  // `other`. sweepFor() runs the waveform for about budgetUs and returns, so
  // the main loop can read serial in between.
  void setSheet(int axis, int centre, int width, float hz, float round, int other);
  void sweepFor(uint32_t budgetUs);
  // One pulse on the FRAME output at the next sweep start (see above).
  void armSheetTrigger(int pulseUs);
  void cancelSheetTrigger();
  
  // Point cloud methods
  void clearPointCloud();
  void addPoint(uint16_t x, uint16_t y);
  void setPointCloud(const std::vector<uint16_t>& xCoords, const std::vector<uint16_t>& yCoords);
  void renderPointCloud();  // Render all points in the cloud

};
