// Settings of the door board that are NOT secret. Passwords, the PIN and the Wi-Fi are in secrets.h.
// The pin numbers here are a PROPOSAL until hardware/PINS.md is confirmed on the real board.
#pragma once

// ---- pins (LilyGO T-Display S3: only these header pins are free, the screen uses the rest) ------------------------
// Fingerprint module (R307 / AS608), UART. Its TX goes to PIN_FP_RX, its RX goes to PIN_FP_TX. 3.3 V supply.
#define PIN_FP_RX 44
#define PIN_FP_TX 43
// Lock relay (through a transistor and a diode for a 12 V lock) and buzzer (through a transistor).
#define PIN_RELAY 1
#define PIN_BUZZER 2
// Keypad 3 x 4: four rows, three columns = 7 pins. GPIO 3 and 21 stay free for later (for example a door contact).
#define KEY_ROW_PINS {10, 11, 12, 13}
#define KEY_COL_PINS {16, 17, 18}

// Which level switches the relay on. The lock is open ONLY while the relay is on (the door is locked when power fails).
#define RELAY_ON_LEVEL HIGH
#define BUZZER_ON_LEVEL HIGH

// ---- behaviour ----------------------------------------------------------------------------------------------------
#define UNLOCK_DEFAULT_SECONDS 5   // how long the door stays open (contract: default 5, never more than 30)
#define UNLOCK_MAX_SECONDS 30
#define MAX_FAILS_BEFORE_LOCKOUT 5 // wrong fingers or PINs in a row
#define LOCKOUT_SECONDS 30         // then the board ignores the fingerprint and the keypad for this long
#define PIN_MAX_LENGTH 8
#define PIN_IDLE_SECONDS 10        // a half typed PIN is forgotten after this
#define BUZZER_MAX_SECONDS 600     // an alarm without "seconds" stops by itself after this

// ---- network ------------------------------------------------------------------------------------------------------
#define MQTT_PORT 8883             // TLS. Never port 1883.
#define MQTT_USER "door-board"     // the login name in mosquitto/acl
#define HEALTH_PORT 8000           // the house server, only used to read the time (see syncClock)
