// The brain of the door board (ESP32-S3 T-Display), written WITHOUT any Arduino calls, like plant_core.h.
// door-node.ino reads the keypad and the fingerprint sensor and switches the relay; simulator/hardware/door_sim.py does the
// same with simulated parts. Both run THIS code: the PIN check, the lockout, the unlock timer, the beeps and the messages.
//
// The door never depends on Wi-Fi: fingerprint and keypad work with the network gone. Messages made while offline are lost.
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
#if defined(_WIN32)
#define DOOR_API __declspec(dllexport)
#else
#define DOOR_API
#endif

#define UNLOCK_DEFAULT_S 5      // contract: default 5 seconds, never more than 30
#define UNLOCK_MAX_S 30
#define MAX_FAILS 5             // wrong fingers or PINs in a row, then the board ignores local input
#define LOCKOUT_S 30
#define PIN_MAX_LEN 8
#define PIN_IDLE_S 10           // a half typed PIN is forgotten
#define BUZZER_MAX_S 600        // an alarm without "seconds" stops by itself
#define MAX_USERS 8

#define FINGER_NONE 0
#define FINGER_MATCH 1
#define FINGER_NO_MATCH 2       // a finger was on the sensor and is not enrolled

typedef struct {
  char key;                     // a key pressed in this tick, or 0
  uint8_t finger_event;         // FINGER_*
  uint16_t finger_id;           // who, for FINGER_MATCH
} DoorInputs;

typedef struct {
  uint8_t relay_on;             // 1 = the lock is powered = the door is OPEN
  uint8_t buzzer_on;
  uint8_t locked;
  uint8_t armed;
  uint8_t locked_out;
  uint8_t pin_len;              // how many digits are typed (the screen shows stars, never the digits)
} DoorOutputs;

DOOR_API void door_init(uint32_t now_ms, const char *pin);                     // the relay starts OFF: locked
DOOR_API void door_set_user(uint16_t finger_id, const char *name);
DOOR_API void door_on_connect(void);                                           // online, lock state, buzzer state (retained)
DOOR_API void door_tick(uint32_t now_ms, const DoorInputs *in);                // about every 10 to 50 ms
DOOR_API void door_command(const char *topic, const char *payload, uint32_t now_ms);
DOOR_API int door_pop(char *topic, int topic_cap, char *payload, int payload_cap, int *retained);
DOOR_API void door_outputs(uint32_t now_ms, DoorOutputs *out);                // buzzer_on includes the short feedback beeps

#ifdef __cplusplus
}
#endif
