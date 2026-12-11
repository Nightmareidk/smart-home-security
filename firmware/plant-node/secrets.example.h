// Copy this file to secrets.h (same folder) and fill it in. secrets.h is ignored by Git. Never upload it.
#pragma once

#define WIFI_SSID "your 2.4 GHz Wi-Fi name"
#define WIFI_PASSWORD "your Wi-Fi password"

// The laptop that runs the broker. Use a FIXED address (a reservation in the router).
// It must be the same text as a name in the broker's certificate: run
//   secure_broker.py setup --hostname 192.168.1.107
// and give the same text here.
#define SERVER_HOST "192.168.1.107"

// This board's own broker password, from the person who runs the broker. Never another board's.
#define MQTT_PASSWORD "password of plant-board"

// The broker's certificate authority: the content of ca.crt (not secret, but it belongs to your laptop).
static const char CA_CERT[] = R"EOF(
-----BEGIN CERTIFICATE-----
paste the lines of ca.crt here
-----END CERTIFICATE-----
)EOF";
