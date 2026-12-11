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

// ---- timing ---------------------------------------------------------------------------------------------------------
#define FINGER_POLL_MS 150         // how often the fingerprint sensor is asked if a finger is on the glass
#define TICK_MS 20                 // the door logic runs this often. It never waits for Wi-Fi: the network has its own task
