// Door board: LilyGO T-Display S3 (ESP32-S3). R307/AS608 fingerprint sensor, 3 x 4 keypad, lock relay, buzzer, status screen.
// All decisions are in door_core.cpp (the PIN check, lockout, unlock timer, messages), which is also what the simulation runs.
// The door never waits for the network: Wi-Fi and MQTT run in their own task on the other core, so the fingerprint and
// keypad work with Wi-Fi gone, the broker down, or the router off.
#include <Adafruit_Fingerprint.h>
#include <Keypad.h>
#include <TFT_eSPI.h>  // one-time setup: see firmware/README.md (select Setup206_LilyGo_T_Display_S3)

#include "config.h"
#include "door_core.h"
#include "secrets.h"  // copy secrets.example.h to secrets.h

#define BOARD_USER "door-board"
#define BOARD_STATUS_TOPIC "home/node/door/status"
#include "board_net.h"

static const char KEYS[4][3] = {{'1', '2', '3'}, {'4', '5', '6'}, {'7', '8', '9'}, {'*', '0', '#'}};
static byte rowPins[4] = KEY_ROW_PINS;
static byte colPins[3] = KEY_COL_PINS;
static Keypad keypad = Keypad(makeKeymap(KEYS), rowPins, colPins, 4, 3);
static Adafruit_Fingerprint finger(&Serial1);
static TFT_eSPI tft;

static SemaphoreHandle_t coreLock;  // door_core is not thread safe: the door loop and the network task take turns
static bool fingerOk = false;
static uint32_t nextFinger = 0, nextTick = 0, nextDraw = 0;
static uint32_t lastDrawKey = 0xFFFFFFFF;

static void drive(const DoorOutputs &o) {
  digitalWrite(PIN_RELAY, o.relay_on ? RELAY_ON_LEVEL : !RELAY_ON_LEVEL);
  digitalWrite(PIN_BUZZER, o.buzzer_on ? BUZZER_ON_LEVEL : !BUZZER_ON_LEVEL);
}

// ---- screen ---------------------------------------------------------------------------------------------------------
static void draw(const DoorOutputs &o, bool online) {
  uint32_t key = (o.locked << 0) | (o.armed << 1) | (o.locked_out << 2) | (o.pin_len << 3) | (online << 8);
  if (key == lastDrawKey) return;
  lastDrawKey = key;
  tft.fillScreen(TFT_BLACK);
  tft.setTextColor(o.locked ? TFT_GREEN : TFT_RED, TFT_BLACK);
  tft.setTextSize(4);
  tft.setCursor(20, 20);
  tft.print(o.locked ? "LOCKED" : "OPEN");
  tft.setTextSize(2);
  tft.setTextColor(TFT_WHITE, TFT_BLACK);
  tft.setCursor(20, 80);
  tft.print(o.armed ? "System armed" : "System disarmed");
  tft.setCursor(20, 105);
  tft.setTextColor(online ? TFT_CYAN : TFT_ORANGE, TFT_BLACK);
  tft.print(online ? "Online" : "Offline (door still works)");
  tft.setTextColor(o.locked_out ? TFT_RED : TFT_YELLOW, TFT_BLACK);
  tft.setCursor(20, 135);
  if (o.locked_out) tft.print("Too many tries. Wait.");
  else for (int i = 0; i < o.pin_len; i++) tft.print('*');  // stars only, never the digits
}

// ---- network task (core 0) ------------------------------------------------------------------------------------------
static void onMessage(char *topic, byte *payload, unsigned int len) {
  char body[120];
  if (len >= sizeof body) return;
  memcpy(body, payload, len);
  body[len] = 0;
  xSemaphoreTake(coreLock, portMAX_DELAY);
  door_command(topic, body, millis());
  xSemaphoreGive(coreLock);
}

static void onConnect() {
  g_mqtt.setCallback(onMessage);
  g_mqtt.subscribe("home/door/command");
  g_mqtt.subscribe("home/actuator/buzzer/command");
  g_mqtt.subscribe("home/security/armed");
  xSemaphoreTake(coreLock, portMAX_DELAY);
  door_on_connect();
  xSemaphoreGive(coreLock);
}

static void networkTask(void *) {
  g_tls.setHandshakeTimeout(5);
  for (;;) {
    netWifiStep();
    netClockStep();
    netMqttStep(onConnect);
    char topic[48], payload[120];
    int retained;
    for (;;) {
      xSemaphoreTake(coreLock, portMAX_DELAY);
      int got = door_pop(topic, sizeof topic, payload, sizeof payload, &retained);
      xSemaphoreGive(coreLock);
      if (!got) break;
      if (g_mqtt.connected()) g_mqtt.publish(topic, payload, retained != 0);  // while offline a message is dropped
    }
    vTaskDelay(pdMS_TO_TICKS(20));
  }
}

// ---- fingerprint ----------------------------------------------------------------------------------------------------
static void pollFinger(DoorInputs &in) {
  if (!fingerOk) return;
  static bool counted = false;  // one touch counts once: a held finger must not fill the log or start the lockout
  uint8_t got = finger.getImage();
  if (got == FINGERPRINT_NOFINGER) { counted = false; return; }
  if (got != FINGERPRINT_OK || counted) return;
  if (finger.image2Tz() != FINGERPRINT_OK) return;  // a bad picture: ask the person to try again, say nothing
  uint8_t r = finger.fingerFastSearch();
  if (r == FINGERPRINT_OK) { in.finger_event = FINGER_MATCH; in.finger_id = finger.fingerID; counted = true; }
  else if (r == FINGERPRINT_NOTFOUND) { in.finger_event = FINGER_NO_MATCH; counted = true; }
}

void setup() {
  pinMode(PIN_RELAY, OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_RELAY, !RELAY_ON_LEVEL);  // locked before anything else
  digitalWrite(PIN_BUZZER, !BUZZER_ON_LEVEL);
  pinMode(15, OUTPUT);
  digitalWrite(15, HIGH);  // T-Display S3: power for the screen (needed on battery)
  tft.init();
  tft.setRotation(1);
  pinMode(TFT_BL, OUTPUT);
  digitalWrite(TFT_BL, HIGH);
  Serial.begin(115200);
  Serial1.begin(57600, SERIAL_8N1, PIN_FP_RX, PIN_FP_TX);
  fingerOk = finger.verifyPassword();
  Serial.println(fingerOk ? "fingerprint sensor found" : "fingerprint sensor NOT found: the keypad still works");
  coreLock = xSemaphoreCreateMutex();
  clockFromBuild();
  door_init(millis(), KEYPAD_PIN);
  for (const auto &u : FINGER_USERS) door_set_user(u.id, u.name);
  xTaskCreatePinnedToCore(networkTask, "net", 12288, nullptr, 1, nullptr, 0);
}

void loop() {
  uint32_t now = millis();
  if ((int32_t)(now - nextTick) < 0) { delay(1); return; }
  nextTick = now + TICK_MS;
  DoorInputs in = {};
  in.key = keypad.getKey();
  if ((int32_t)(now - nextFinger) >= 0) { nextFinger = now + FINGER_POLL_MS; pollFinger(in); }
  DoorOutputs out;
  xSemaphoreTake(coreLock, portMAX_DELAY);
  door_tick(now, &in);
  door_outputs(now, &out);
  xSemaphoreGive(coreLock);
  drive(out);
  if ((int32_t)(now - nextDraw) >= 0) { nextDraw = now + 200; draw(out, g_mqtt.connected()); }
}
