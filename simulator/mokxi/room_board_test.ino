// Room and camera board test (ESP32-S3-CAM), for the Mokxi online simulator (app.mokxi.com).
// build.py puts plant_core.h, plant_core.cpp and mic_level.h above this part.
// Mic: INMP441. VDD to 3V3, GND and L/R to GND, SCK to 14, WS to 40, SD to 1.
// The camera is not simulated. The smoke sensor must be on 5 V, with 10k and 20k resistors on its DO wire.
#include <Wire.h>
#include <driver/i2s.h>
#include <Adafruit_Sensor.h>
#include <Adafruit_BME680.h>
#include <DHT.h>

Adafruit_BME680 bme;
DHT dht(21, DHT22);
const int PIN_MIC_SD = 1, PIN_MIC_SCK = 14, PIN_MIC_WS = 40, PIN_SOIL2 = 2, PIN_SOIL1 = 3, PIN_MQ = 38, PIN_FLAME = 39, PIN_BUZ = 47;
PlantInputs in;
uint32_t lastTick = 0, lastRead = 0, lastBme = 0;
String line;

// Relays on the PCF8574 pin expander: P0 room light, P1 grow light, P2 pump, P3 fan, P4 fog. 0 = relay on.
uint8_t relayByte = 0xFF;
void writeRelays() {
  PlantOutputs o;
  plant_outputs(&o);
  uint8_t on = o.light | (o.growlight << 1) | (o.pump << 2) | (o.fan << 3) | (o.humidifier << 4);
  uint8_t b = ~on;
  if (b != relayByte) {
    relayByte = b;
    Wire.beginTransmission(0x20);
    Wire.write(b);
    int e = Wire.endTransmission();
    Serial.printf("%.1fs RELAYS light=%d grow=%d pump=%d fan=%d fog=%d i2c=%d\n", millis() / 1000.0,
                  o.light, o.growlight, o.pump, o.fan, o.humidifier, e);
  }
}

// The INMP441 is a digital (I2S) mic. The buffer holds 256 ms, so slow sensor reads do not lose a clap.
bool micOk = false;
float micDc = 0;
uint32_t micHeard = 0;  // last time the mic sent anything but zeros
int32_t micBuf[4096];

bool micBegin() {
  i2s_config_t cfg = {};
  cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX);
  cfg.sample_rate = MIC_RATE;
  cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
  cfg.channel_format = I2S_CHANNEL_FMT_ONLY_LEFT;
  cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  cfg.dma_buf_count = 8;
  cfg.dma_buf_len = 512;
  i2s_pin_config_t pins = {};
  pins.mck_io_num = I2S_PIN_NO_CHANGE;
  pins.bck_io_num = PIN_MIC_SCK;
  pins.ws_io_num = PIN_MIC_WS;
  pins.data_out_num = I2S_PIN_NO_CHANGE;
  pins.data_in_num = PIN_MIC_SD;
  return i2s_driver_install(I2S_NUM_0, &cfg, 0, NULL) == ESP_OK && i2s_set_pin(I2S_NUM_0, &pins) == ESP_OK;
}

void micRead() {
  if (!micOk) return;
  size_t bytes = 0;
  i2s_read(I2S_NUM_0, micBuf, sizeof micBuf, &bytes, 0);  // no waiting: "timeout" only means the buffer is not full yet
  int n = bytes / sizeof micBuf[0];
  uint32_t now = millis();
  for (int i = 0; i < n; i++)
    if (micBuf[i]) { micHeard = now; break; }
  for (int i = 0; i + MIC_CHUNK <= n; i += MIC_CHUNK) {
    uint32_t age = (n - i - MIC_CHUNK) / (MIC_RATE / 1000);
    plant_mic_sample(now - age, mic_level(micBuf + i, MIC_CHUNK, &micDc));
  }
}

void setup() {
  Serial.begin(115200);
  Wire.begin(41, 42);
  in.bme_ok = bme.begin(0x77) ? 1 : 0;
  dht.begin();
  pinMode(PIN_MQ, INPUT);
  pinMode(PIN_FLAME, INPUT);
  pinMode(PIN_BUZ, OUTPUT);
  Serial.println(in.bme_ok ? "BME680 found" : "BME680 NOT found");
  micOk = micBegin();
  Serial.println(micOk ? "INMP441 started" : "INMP441 NOT started");
  plant_init(millis());
  plant_on_connect();
}

void loop() {
  uint32_t now = millis();
  micRead();
  if (now - lastBme >= 1000) {
    lastBme = now;
    if (in.bme_ok && bme.performReading()) {
      in.bme_temp_c = bme.temperature;
      in.bme_humidity = bme.humidity;
      in.bme_pressure_hpa = bme.pressure / 100.0;
      in.bme_gas_ohm = bme.gas_resistance;
    }
  }
  if (now - lastTick >= 100) {
    lastTick = now;
    in.soil1_adc = analogRead(PIN_SOIL1);
    in.soil2_adc = analogRead(PIN_SOIL2);
    in.gas_adc = digitalRead(PIN_MQ) == LOW ? GAS_FULL_ADC : GAS_CLEAN_ADC;
    in.flame_pin_low = digitalRead(PIN_FLAME) == LOW;
    plant_tick(now, &in);
    writeRelays();
    digitalWrite(PIN_BUZ, in.flame_pin_low || (now > 20000 && in.gas_adc == GAS_FULL_ADC));
  }
  while (Serial.available()) {  // type: topic {json}
    char c = Serial.read();
    if (c == '\n') {
      int s = line.indexOf(' ');
      if (s > 0) {
        plant_command(line.substring(0, s).c_str(), line.substring(s + 1).c_str(), millis());
        Serial.println("command: " + line);
      }
      line = "";
    } else {
      line += c;
    }
  }
  char t[80], p[200];
  int ret;
  while (plant_pop(t, sizeof t, p, sizeof p, &ret)) {
    Serial.print(millis() / 1000.0, 1);
    Serial.print("s ");
    Serial.print(t);
    Serial.print(" ");
    Serial.println(p);
  }
  if (now - lastRead >= 5000) {
    lastRead = now;
    if (!micOk || millis() - micHeard > 5000) Serial.println("INMP441 silent: check 3V3, GND, L/R and pins 14, 40, 1");
    Serial.printf("%.1fs RAW bmeT=%.2f bmeH=%.2f dhtT=%.1f dhtH=%.1f soil1=%d soil2=%d mqDO=%d flameDO=%d buzzer=%d\n",
                  now / 1000.0, in.bme_temp_c, in.bme_humidity, dht.readTemperature(), dht.readHumidity(),
                  in.soil1_adc, in.soil2_adc, digitalRead(PIN_MQ), digitalRead(PIN_FLAME), digitalRead(PIN_BUZ));
  }
  delay(1);
}
