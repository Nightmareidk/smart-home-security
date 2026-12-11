#include "plant_core.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace {

const int NDEV = 5;
const char *const DEV[NDEV] = {"light", "growlight", "pump", "fan", "humidifier"};

struct Msg { char topic[64]; char payload[200]; uint8_t retained; };
const int QN = 32;
Msg queue_[QN];
int qhead = 0, qtail = 0;

bool on_[NDEV];
bool has_off_[NDEV];
uint32_t off_at_[NDEV];

// readings (filtered)
const int WIN = 16;
uint16_t soil_win[2][WIN];
int soil_n = 0, soil_i = 0;
uint16_t gas_win[WIN];
int gas_n = 0, gas_i = 0;
uint8_t flame_run = 0, flame_clear_run = 0;
bool flame_state = false;
uint32_t boot_ms = 0;
uint32_t next_env = 0, next_soil = 0, next_fire = 0;
bool fire_changed = false;

// microphone
float mic_bias = 2048.0f;
uint32_t last_clap = 0, clap_refractory_until = 0;
bool have_clap = false;

inline bool due(uint32_t now, uint32_t t) { return (int32_t)(now - t) >= 0; }

void push(const char *topic, const char *payload, bool retained) {
  int next = (qtail + 1) % QN;
  if (next == qhead) qhead = (qhead + 1) % QN;  // queue full: drop the oldest, never block
  snprintf(queue_[qtail].topic, sizeof queue_[qtail].topic, "%s", topic);
  snprintf(queue_[qtail].payload, sizeof queue_[qtail].payload, "%s", payload);
  queue_[qtail].retained = retained ? 1 : 0;
  qtail = next;
}

void push_state(int d) {
  char topic[64], body[32];
  snprintf(topic, sizeof topic, "home/actuator/%s/state", DEV[d]);
  snprintf(body, sizeof body, "{\"on\": %s}", on_[d] ? "true" : "false");
  push(topic, body, true);
}

void set_device(int d, bool on, bool has_off, uint32_t off_at) {
  bool changed = on_[d] != on;
  on_[d] = on;
  has_off_[d] = on && has_off;
  off_at_[d] = off_at;
  if (changed) push_state(d);
}

float clampf(float v, float lo, float hi) { return v < lo ? lo : (v > hi ? hi : v); }

uint16_t average(const uint16_t *w, int n) {
  uint32_t s = 0;
  for (int i = 0; i < n; i++) s += w[i];
  return n ? (uint16_t)(s / n) : 0;
}

// Tiny JSON reading, enough for {"action": "on", "seconds": 10}. Anything else is ignored.
bool read_action(const char *json, char *out, int cap) {
  const char *p = strstr(json, "\"action\"");
  if (!p) return false;
  p = strchr(p + 8, ':');
  if (!p) return false;
  p = strchr(p, '"');
  if (!p) return false;
  p++;
  int i = 0;
  while (*p && *p != '"' && i < cap - 1) out[i++] = *p++;
  out[i] = 0;
  return *p == '"';
}

bool read_seconds(const char *json, long *out) {
  const char *p = strstr(json, "\"seconds\"");
  if (!p) return false;
  p = strchr(p + 9, ':');
  if (!p) return false;
  p++;
  while (*p == ' ') p++;
  char *end = 0;
  double v = strtod(p, &end);
  if (end == p || v != v || v < 1 || v > 86400) return false;
  *out = (long)v;
  return true;
}

void send_env(const PlantInputs *in) {
  if (!in->bme_ok) return;  // a sensor that does not answer sends nothing: no made-up values
  char body[160];
  float iaq = 100.0f * (log10f(in->bme_gas_ohm) - log10f(IAQ_BAD_OHM)) / (log10f(IAQ_GOOD_OHM) - log10f(IAQ_BAD_OHM));
  iaq = clampf(iaq, 0, 100);
  int n = snprintf(body, sizeof body, "{\"temp_c\": %.1f, \"humidity\": %.1f", in->bme_temp_c, in->bme_humidity);
  if (in->bme_gas_ohm > 0) n += snprintf(body + n, sizeof body - n, ", \"iaq\": %d", (int)(iaq + 0.5f));
  if (in->bme_pressure_hpa > 300) n += snprintf(body + n, sizeof body - n, ", \"pressure_hpa\": %d", (int)(in->bme_pressure_hpa + 0.5f));
  snprintf(body + n, sizeof body - n, "}");
  push("home/env/bathroom", body, false);
}

void send_soil() {
  char body[160];
  int n = snprintf(body, sizeof body, "{\"plants\": [");
  bool first = true;
  for (int p = 0; p < 2; p++) {
    uint16_t adc = average(soil_win[p], soil_n);
    if (adc < SOIL_FAULT_LOW || adc > SOIL_FAULT_HIGH) continue;  // loose wire: leave this plant out
    float pct = clampf(100.0f * (float)(SOIL_DRY_ADC - adc) / (float)(SOIL_DRY_ADC - SOIL_WET_ADC), 0, 100);
    n += snprintf(body + n, sizeof body - n, "%s{\"id\": %d, \"moisture_pct\": %d}", first ? "" : ", ", p + 1, (int)(pct + 0.5f));
    first = false;
  }
  if (first) return;  // no plant could be read
  snprintf(body + n, sizeof body - n, "]}");
  push("home/plant/soil", body, false);
}

void send_fire(uint32_t now) {
  char body[96];
  int n = snprintf(body, sizeof body, "{\"flame\": %s", flame_state ? "true" : "false");
  if ((uint32_t)(now - boot_ms) >= GAS_WARMUP_MS && gas_n > 0) {
    float lvl = clampf(100.0f * (float)(average(gas_win, gas_n) - GAS_CLEAN_ADC) / (float)(GAS_FULL_ADC - GAS_CLEAN_ADC), 0, 100);
    n += snprintf(body + n, sizeof body - n, ", \"gas_level\": %d", (int)(lvl + 0.5f));
  }
  snprintf(body + n, sizeof body - n, "}");
  push("home/sensor/fire", body, false);
}

}  // namespace

extern "C" {

void plant_init(uint32_t now_ms) {
  qhead = qtail = 0;
  for (int d = 0; d < NDEV; d++) { on_[d] = false; has_off_[d] = false; off_at_[d] = 0; }  // every relay starts OFF
  soil_n = soil_i = gas_n = gas_i = 0;
  flame_run = flame_clear_run = 0;
  flame_state = false;
  boot_ms = now_ms;
  next_env = next_soil = next_fire = now_ms + 1000;
  mic_bias = 2048.0f;
  have_clap = false;
  last_clap = clap_refractory_until = 0;
}

void plant_on_connect(void) {
  push("home/node/plant/status", "{\"online\": true}", true);
  for (int d = 0; d < NDEV; d++) push_state(d);
}

void plant_mic_sample(uint32_t now_ms, uint16_t adc) {
  float x = (float)adc;
  float amp = fabsf(x - mic_bias);
  if (amp < CLAP_AMPLITUDE / 2) mic_bias += (x - mic_bias) * 0.002f;  // follow the resting level slowly, never during a bang
  if (have_clap && (uint32_t)(now_ms - last_clap) > CLAP_MAX_GAP_MS) have_clap = false;
  if (amp < CLAP_AMPLITUDE || !due(now_ms, clap_refractory_until)) return;
  clap_refractory_until = now_ms + CLAP_MIN_GAP_MS;  // one bang is one clap, however long it rings
  if (have_clap && (uint32_t)(now_ms - last_clap) >= CLAP_MIN_GAP_MS) {
    have_clap = false;
    clap_refractory_until = now_ms + CLAP_MAX_GAP_MS;  // ignore the echo and a third clap
    set_device(0, !on_[0], false, 0);                  // two claps toggle the light; the normal state message tells the server
  } else {
    have_clap = true;
    last_clap = now_ms;
  }
}

void plant_tick(uint32_t now_ms, const PlantInputs *in) {
  // sensors, filtered over the last second and a half
  soil_win[0][soil_i] = in->soil1_adc;
  soil_win[1][soil_i] = in->soil2_adc;
  soil_i = (soil_i + 1) % WIN;
  if (soil_n < WIN) soil_n++;
  gas_win[gas_i] = in->gas_adc;
  gas_i = (gas_i + 1) % WIN;
  if (gas_n < WIN) gas_n++;

  // flame: three equal reads in a row, so one flicker does nothing
  if (in->flame_pin_low) { flame_run = flame_run < 255 ? flame_run + 1 : 255; flame_clear_run = 0; }
  else { flame_clear_run = flame_clear_run < 255 ? flame_clear_run + 1 : 255; flame_run = 0; }
  if (!flame_state && flame_run >= 3) { flame_state = true; fire_changed = true; }
  if (flame_state && flame_clear_run >= 10) { flame_state = false; fire_changed = true; }

  // timers of the switches: the pump (and anything with "seconds") turns itself off
  for (int d = 0; d < NDEV; d++)
    if (on_[d] && has_off_[d] && due(now_ms, off_at_[d])) set_device(d, false, false, 0);

  if (due(now_ms, next_env)) { next_env = now_ms + ENV_EVERY_MS; send_env(in); }
  if (due(now_ms, next_soil) && soil_n >= 4) { next_soil = now_ms + SOIL_EVERY_MS; send_soil(); }
  if (fire_changed || due(now_ms, next_fire)) { fire_changed = false; next_fire = now_ms + FIRE_EVERY_MS; send_fire(now_ms); }
}

void plant_command(const char *topic, const char *payload, uint32_t now_ms) {
  if (!topic || !payload) return;
  static const char prefix[] = "home/actuator/";
  static const char suffix[] = "/command";
  size_t tl = strlen(topic);
  if (tl <= sizeof prefix + sizeof suffix - 2 || strncmp(topic, prefix, sizeof prefix - 1) != 0) return;
  if (strcmp(topic + tl - (sizeof suffix - 1), suffix) != 0) return;
  char name[24];
  size_t nl = tl - (sizeof prefix - 1) - (sizeof suffix - 1);
  if (nl >= sizeof name) return;
  memcpy(name, topic + sizeof prefix - 1, nl);
  name[nl] = 0;
  int d = -1;
  for (int i = 0; i < NDEV; i++) if (strcmp(name, DEV[i]) == 0) d = i;
  if (d < 0) return;  // buzzer and heater are not on this board
  if (strlen(payload) > 120) return;

  char action[8];
  if (!read_action(payload, action, sizeof action)) return;
  if (strcmp(action, "off") == 0) { set_device(d, false, false, 0); return; }
  if (strcmp(action, "on") != 0) return;
  long seconds = 0;
  bool has = read_seconds(payload, &seconds);
  if (d == 2) {  // the pump ALWAYS has a limit
    if (!has) seconds = PUMP_DEFAULT_S;
    if (seconds > PUMP_MAX_S) seconds = PUMP_MAX_S;
    has = true;
  }
  set_device(d, true, has, now_ms + (uint32_t)seconds * 1000u);
}

int plant_pop(char *topic, int topic_cap, char *payload, int payload_cap, int *retained) {
  if (qhead == qtail) return 0;
  snprintf(topic, topic_cap, "%s", queue_[qhead].topic);
  snprintf(payload, payload_cap, "%s", queue_[qhead].payload);
  *retained = queue_[qhead].retained;
  qhead = (qhead + 1) % QN;
  return 1;
}

void plant_outputs(PlantOutputs *out) {
  out->light = on_[0]; out->growlight = on_[1]; out->pump = on_[2]; out->fan = on_[3]; out->humidifier = on_[4];
}

}  // extern "C"
