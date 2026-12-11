// Wi-Fi, clock, and the secure MQTT connection, shared by the boards. The three copies (door-node, plant-node, cam-node)
// must stay identical: change one, copy it to the other two.
//
// The sketch defines before including this file:  BOARD_USER (login name), BOARD_STATUS_TOPIC, and has a secrets.h with
// WIFI_SSID, WIFI_PASSWORD, SERVER_HOST, MQTT_PASSWORD, CA_CERT.
#pragma once
#include <PubSubClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <sys/time.h>
#include <time.h>

#define NET_MQTT_PORT 8883  // TLS only. There is no plain connection in this firmware.

static WiFiClientSecure g_tls;
static PubSubClient g_mqtt(g_tls);
static bool g_clockSet = false;       // true once the clock came from the network (not only from the build time)
static uint32_t g_nextWifi = 0, g_nextMqtt = 0, g_mqttWait = 1000;

// ---- the clock -----------------------------------------------------------------------------------------------------
// TLS checks the dates in the broker's certificate, so the board needs a roughly right clock even with no internet.
// 1. At start the clock is set to the day this firmware was built (+ 14 h for time zones). The certificate is always
//    older than that, because ca.crt is put into secrets.h before building.
// 2. Once Wi-Fi is up: internet time (NTP), or if there is no internet, the "Date" header of the house server.
static time_t buildTime() {
  char mon[4];
  int d, y, hh, mm, ss;
  static const char *months = "JanFebMarAprMayJunJulAugSepOctNovDec";
  sscanf(__DATE__, "%3s %d %d", mon, &d, &y);
  sscanf(__TIME__, "%d:%d:%d", &hh, &mm, &ss);
  struct tm t = {};
  t.tm_year = y - 1900;
  t.tm_mon = (strstr(months, mon) - months) / 3;
  t.tm_mday = d;
  t.tm_hour = hh;
  t.tm_min = mm;
  t.tm_sec = ss;
  setenv("TZ", "UTC0", 1);
  tzset();
  return mktime(&t) + 14 * 3600;
}

static void clockFromBuild() {
  struct timeval tv = {buildTime(), 0};
  settimeofday(&tv, nullptr);
}

static bool clockFromServer() {
  WiFiClient c;
  if (!c.connect(SERVER_HOST, 8000, 3000)) return false;
  c.print("HEAD /api/health HTTP/1.0\r\nHost: " SERVER_HOST "\r\n\r\n");
  uint32_t end = millis() + 3000;
  while (millis() < end) {
    String line = c.readStringUntil('\n');
    if (line.startsWith("date:") || line.startsWith("Date:")) {
      struct tm t = {};
      if (strptime(line.c_str() + 5, " %a, %d %b %Y %H:%M:%S", &t)) {
        struct timeval tv = {mktime(&t), 0};
        settimeofday(&tv, nullptr);
        return true;
      }
    }
    if (line == "\r" || line.length() == 0) break;
  }
  return false;
}

static void netClockStep() {
  if (g_clockSet || WiFi.status() != WL_CONNECTED) return;
  configTime(0, 0, "pool.ntp.org", "time.google.com");
  uint32_t end = millis() + 4000;
  while (millis() < end && time(nullptr) < buildTime() - 14 * 3600 + 60) delay(100);
  if (time(nullptr) > buildTime() + 3600) {  // NTP moved the clock to the real time
    g_clockSet = true;
    return;
  }
  clockFromBuild();  // NTP did not answer: go back to the safe floor, then ask the house server
  g_clockSet = clockFromServer();
}

// ---- Wi-Fi (station mode: the board joins YOUR router, 2.4 GHz only) -----------------------------------------------
static void netWifiStep() {
  if (WiFi.status() == WL_CONNECTED) return;
  if ((int32_t)(millis() - g_nextWifi) < 0) return;
  g_nextWifi = millis() + 10000;
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

// ---- MQTT over TLS, with the board's own login, a last will, and waiting longer after each failure ----------------
// Returns true when connected. onConnect() runs right after a (re)connect: subscribe and publish the first messages there.
template <typename F>
static bool netMqttStep(F onConnect) {
  if (WiFi.status() != WL_CONNECTED) return false;
  if (g_mqtt.connected()) { g_mqtt.loop(); return true; }
  if ((int32_t)(millis() - g_nextMqtt) < 0) return false;
  g_tls.setCACert(CA_CERT);  // never setInsecure(): that would switch the certificate check off
  g_mqtt.setServer(SERVER_HOST, NET_MQTT_PORT);
  g_mqtt.setBufferSize(512);
  g_mqtt.setKeepAlive(30);
  bool ok = g_mqtt.connect(BOARD_USER, BOARD_USER, MQTT_PASSWORD, BOARD_STATUS_TOPIC, 1, true, "{\"online\": false}");
  if (ok) {
    g_mqttWait = 1000;
    onConnect();
    return true;
  }
  g_nextMqtt = millis() + g_mqttWait;
  g_mqttWait = g_mqttWait >= 30000 ? 30000 : g_mqttWait * 2;  // 1, 2, 4 ... 30 seconds
  return false;
}
