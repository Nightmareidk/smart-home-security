// Plant board: ESP32-C3 Super Mini. BME680, two soil sensors, MQ-2, flame module, MAX9814 microphone, and five relays
// (light, grow light, pump, fan, humidifier). All decisions are in plant_core.cpp, which is also what the simulation runs.
// This file only does the hardware: pins, sensors, Wi-Fi, MQTT. Pin numbers: hardware/PINS.md.
#include <Adafruit_BME680.h>
#include <Wire.h>

#include "plant_core.h"
#include "secrets.h"  // copy secrets.example.h to secrets.h

#define BOARD_USER "plant-board"
#define BOARD_STATUS_TOPIC "home/node/plant/status"
#include "board_net.h"

// ---- pins (ESP32-C3 Super Mini). Analog sensors on ADC1 only (GPIO 0 to 4): ADC2 stops working when Wi-Fi is on. -----
#define PIN_SOIL1 0
#define PIN_SOIL2 1
#define PIN_GAS 2
#define PIN_MIC 3
#define PIN_FLAME 4       // module output: LOW when a flame is seen
#define PIN_SDA 8
#define PIN_SCL 9
#define PIN_R_LIGHT 5
#define PIN_R_GROW 6
#define PIN_R_PUMP 7
#define PIN_R_FAN 10
#define PIN_R_HUMID 20
#define RELAY_ON HIGH     // change to LOW for relay boards that switch on with a low signal

static Adafruit_BME680 bme;
static bool bmeReady = false, bmeWaiting = false;
static float lastT = 0, lastH = 0, lastP = 0, lastG = 0;
static bool lastBmeOk = false;
static uint32_t nextMic = 0, nextTick = 0, bmeStartedAt = 0;

static void relay(int pin, uint8_t on) { digitalWrite(pin, on ? RELAY_ON : !RELAY_ON); }

static void applyOutputs() {
  PlantOutputs o;
  plant_outputs(&o);
  relay(PIN_R_LIGHT, o.light);
  relay(PIN_R_GROW, o.growlight);
  relay(PIN_R_PUMP, o.pump);
  relay(PIN_R_FAN, o.fan);
  relay(PIN_R_HUMID, o.humidifier);
}

static void onMessage(char *topic, byte *payload, unsigned int len) {
  char body[160];
  if (len >= sizeof body) return;  // far bigger than any real command
  memcpy(body, payload, len);
  body[len] = 0;
  plant_command(topic, body, millis());
  applyOutputs();
}

static void onConnect() {
  g_mqtt.setCallback(onMessage);
  g_mqtt.subscribe("home/actuator/light/command");
  g_mqtt.subscribe("home/actuator/growlight/command");
  g_mqtt.subscribe("home/actuator/pump/command");
  g_mqtt.subscribe("home/actuator/fan/command");
  g_mqtt.subscribe("home/actuator/humidifier/command");
  plant_on_connect();
}

static void drain() {
  char topic[64], payload[200];
  int retained;
  while (g_mqtt.connected() && plant_pop(topic, sizeof topic, payload, sizeof payload, &retained))
    g_mqtt.publish(topic, payload, retained != 0);
}

// The BME680 measures in the background (about 0.2 s): start it, and pick up the result later, so the microphone is
// never starved.
static void bmeStep(uint32_t now) {
  if (!bmeReady) return;
  if (!bmeWaiting) {
    if (bme.beginReading()) { bmeWaiting = true; bmeStartedAt = now; }
    return;
  }
  if (now - bmeStartedAt < 250) return;
  bmeWaiting = false;
  if (bme.endReading()) {
    lastT = bme.temperature; lastH = bme.humidity; lastP = bme.pressure / 100.0f; lastG = bme.gas_resistance;
    lastBmeOk = true;
  } else {
    lastBmeOk = false;
  }
}

void setup() {
  pinMode(PIN_R_LIGHT, OUTPUT); pinMode(PIN_R_GROW, OUTPUT); pinMode(PIN_R_PUMP, OUTPUT);
  pinMode(PIN_R_FAN, OUTPUT); pinMode(PIN_R_HUMID, OUTPUT);
  applyOutputs();  // every relay OFF before anything else
  pinMode(PIN_FLAME, INPUT_PULLUP);
  analogReadResolution(12);
  Serial.begin(115200);
  Wire.begin(PIN_SDA, PIN_SCL);
  bmeReady = bme.begin(0x76) || bme.begin(0x77);
  if (bmeReady) {
    bme.setTemperatureOversampling(BME680_OS_8X);
    bme.setHumidityOversampling(BME680_OS_2X);
    bme.setPressureOversampling(BME680_OS_4X);
    bme.setGasHeater(320, 150);
  }
  Serial.println(bmeReady ? "BME680 found" : "BME680 NOT found: no climate readings will be sent");
  clockFromBuild();
  plant_init(millis());
}

void loop() {
  uint32_t now = millis();
  netWifiStep();
  netClockStep();
  netMqttStep(onConnect);

  if ((int32_t)(micros() / 1000 - nextMic) >= 0) {  // 1 kHz microphone
    nextMic = micros() / 1000 + 1;
    plant_mic_sample(now, analogRead(PIN_MIC));
  }
  if ((int32_t)(now - nextTick) >= 0) {
    nextTick = now + 100;
    bmeStep(now);
    PlantInputs in;
    in.soil1_adc = analogRead(PIN_SOIL1);
    in.soil2_adc = analogRead(PIN_SOIL2);
    in.gas_adc = analogRead(PIN_GAS);
    in.flame_pin_low = digitalRead(PIN_FLAME) == LOW;
    in.bme_ok = lastBmeOk;
    in.bme_temp_c = lastT; in.bme_humidity = lastH; in.bme_pressure_hpa = lastP; in.bme_gas_ohm = lastG;
    plant_tick(now, &in);
    applyOutputs();
    drain();
  }
}
