// Camera board: ESP32-CAM (AI Thinker). Serves the picture to the laptop AI over Wi-Fi and tells the broker it is online.
//   http://<ip>/stream   MJPEG video          http://<ip>/capture   one JPEG
// VGA 640 x 480, JPEG quality 12. Only ONE viewer at a time (the AI program): a second one gets "busy".
#include "esp_camera.h"
#include "secrets.h"  // copy secrets.example.h to secrets.h

#define BOARD_USER "cam-board"
#define BOARD_STATUS_TOPIC "home/node/cam/status"
#include "board_net.h"

// AI Thinker ESP32-CAM pins (fixed by the board)
#define PWDN_GPIO_NUM 32
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 0
#define SIOD_GPIO_NUM 26
#define SIOC_GPIO_NUM 27
#define Y9_GPIO_NUM 35
#define Y8_GPIO_NUM 34
#define Y7_GPIO_NUM 39
#define Y6_GPIO_NUM 36
#define Y5_GPIO_NUM 21
#define Y4_GPIO_NUM 19
#define Y3_GPIO_NUM 18
#define Y2_GPIO_NUM 5
#define VSYNC_GPIO_NUM 25
#define HREF_GPIO_NUM 23
#define PCLK_GPIO_NUM 22

static WiFiServer web(80);
static bool camReady = false;
static const char *BOUNDARY = "123456789000000000000987654321";

static bool startCamera() {
  camera_config_t c = {};
  c.ledc_channel = LEDC_CHANNEL_0;
  c.ledc_timer = LEDC_TIMER_0;
  c.pin_d0 = Y2_GPIO_NUM; c.pin_d1 = Y3_GPIO_NUM; c.pin_d2 = Y4_GPIO_NUM; c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM; c.pin_d5 = Y7_GPIO_NUM; c.pin_d6 = Y8_GPIO_NUM; c.pin_d7 = Y9_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM; c.pin_pclk = PCLK_GPIO_NUM; c.pin_vsync = VSYNC_GPIO_NUM; c.pin_href = HREF_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM; c.pin_sccb_scl = SIOC_GPIO_NUM;
  c.pin_pwdn = PWDN_GPIO_NUM; c.pin_reset = RESET_GPIO_NUM;
  c.xclk_freq_hz = 20000000;
  c.pixel_format = PIXFORMAT_JPEG;
  c.frame_size = FRAMESIZE_VGA;
  c.jpeg_quality = 12;
  c.fb_count = 2;
  c.fb_location = CAMERA_FB_IN_PSRAM;
  c.grab_mode = CAMERA_GRAB_LATEST;  // always the newest picture, never an old one
  return esp_camera_init(&c) == ESP_OK;
}

static bool keyOk(const String &request) {
  if (strlen(CAM_KEY) == 0) return true;
  return request.indexOf(String("key=") + CAM_KEY) > 0;
}

static void serve(WiFiClient &cl) {
  cl.setTimeout(2000);
  String request = cl.readStringUntil('\n');
  while (cl.connected()) {  // skip the other header lines
    String h = cl.readStringUntil('\n');
    if (h == "\r" || h.length() == 0) break;
  }
  if (!camReady || !keyOk(request)) { cl.print("HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n"); return; }
  if (request.startsWith("GET /capture")) {
    camera_fb_t *fb = esp_camera_fb_get();
    if (!fb) { cl.print("HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n"); return; }
    cl.printf("HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\nConnection: close\r\n\r\n", (unsigned)fb->len);
    cl.write(fb->buf, fb->len);
    esp_camera_fb_return(fb);
  } else if (request.startsWith("GET /stream")) {
    cl.printf("HTTP/1.1 200 OK\r\nContent-Type: multipart/x-mixed-replace;boundary=%s\r\nConnection: close\r\n\r\n", BOUNDARY);
    while (cl.connected()) {
      camera_fb_t *fb = esp_camera_fb_get();
      if (!fb) break;
      cl.printf("--%s\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n", BOUNDARY, (unsigned)fb->len);
      size_t sent = cl.write(fb->buf, fb->len);
      cl.print("\r\n");
      esp_camera_fb_return(fb);
      if (sent != fb->len) break;
      netMqttStep([] { g_mqtt.publish(BOARD_STATUS_TOPIC, "{\"online\": true}", true); });  // keep the broker connection alive while streaming
    }
  } else {
    cl.print("HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n");
  }
}

void setup() {
  Serial.begin(115200);
  camReady = startCamera();
  Serial.println(camReady ? "camera ready" : "camera did NOT start");
  clockFromBuild();
  web.begin();
}

void loop() {
  netWifiStep();
  netClockStep();
  netMqttStep([] { g_mqtt.publish(BOARD_STATUS_TOPIC, "{\"online\": true}", true); });
  WiFiClient cl = web.available();  // one viewer at a time: the next one waits until this one leaves
  if (cl) { serve(cl); cl.stop(); }
}
