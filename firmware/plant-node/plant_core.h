// The brain of the plant board (ESP32-C3), written WITHOUT any Arduino calls.
//
// The same file runs in two places:
//   1. On the board: plant-node.ino reads the real sensors, hands the numbers to this code, and sends the messages it makes.
//   2. On the laptop: simulator/hardware/plant_sim.py compiles it into a library, feeds it the raw numbers a simulated
//      sensor would give (ADC counts, resistance...), and sends the same messages over MQTT.
// So calibration, filtering, claps, the pump limit, offline sensors and the messages are tested on the real code.
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
#if defined(_WIN32)
#define PLANT_API __declspec(dllexport)
#else
#define PLANT_API
#endif

// ---- calibration (measure these on the real sensors, then change them here) ------------------------------------------
#define SOIL_DRY_ADC 2900      // capacitive soil sensor in air: 12-bit ADC count at 0 %
#define SOIL_WET_ADC 1250      // ... in water: count at 100 %
#define SOIL_FAULT_LOW 200     // a count outside 200..3900 means the wire is loose or shorted: no reading is sent
#define SOIL_FAULT_HIGH 3900
#define GAS_CLEAN_ADC 400      // MQ-2 analog output in clean air (after warm-up) = 0
#define GAS_FULL_ADC 3000      // ... at heavy smoke or gas = 100
#define GAS_WARMUP_MS 20000    // the MQ-2 heater needs time: no gas value until then
#define IAQ_BAD_OHM 5000.0f    // BME680 gas resistance that counts as 0 (bad air)
#define IAQ_GOOD_OHM 200000.0f // ... and as 100 (clean air). A rough guide, not the Bosch BSEC value
#define CLAP_AMPLITUDE 700     // MAX9814 swing above its resting level that counts as a clap
#define CLAP_MIN_GAP_MS 120    // two claps must be at least this far apart, and not more than CLAP_MAX_GAP_MS
#define CLAP_MAX_GAP_MS 1000
#define PUMP_DEFAULT_S 10      // the pump always has a limit (contract: it must)
#define PUMP_MAX_S 30

#define ENV_EVERY_MS 5000
#define SOIL_EVERY_MS 5000
#define FIRE_EVERY_MS 2000

typedef struct {
  uint16_t soil1_adc, soil2_adc;  // 0..4095
  uint16_t gas_adc;               // MQ-2 AO pin
  uint8_t flame_pin_low;          // 1 when the flame module pulls its output LOW (flame seen)
  uint8_t bme_ok;                 // 0 when the BME680 did not answer
  float bme_temp_c, bme_humidity, bme_pressure_hpa, bme_gas_ohm;
} PlantInputs;

typedef struct { uint8_t light, growlight, pump, fan, humidifier; } PlantOutputs;  // 1 = relay on

PLANT_API void plant_init(uint32_t now_ms);
PLANT_API void plant_on_connect(void);                                 // queue "online" and every device state (retained)
PLANT_API void plant_mic_sample(uint32_t now_ms, uint16_t adc);        // call about 1000 to 2000 times a second
PLANT_API void plant_tick(uint32_t now_ms, const PlantInputs *in);     // call about every 100 ms
PLANT_API void plant_command(const char *topic, const char *payload, uint32_t now_ms);
PLANT_API int plant_pop(char *topic, int topic_cap, char *payload, int payload_cap, int *retained);  // 1 = got a message
PLANT_API void plant_outputs(PlantOutputs *out);

#ifdef __cplusplus
}
#endif
