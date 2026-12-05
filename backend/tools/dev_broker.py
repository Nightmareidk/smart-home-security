"""Starts the development broker: Mosquitto with passwords, topic rules and TLS, on 127.0.0.1 only.

This is the same as  python tools/secure_broker.py run . Make the passwords and certificates once first:
    python tools/secure_broker.py setup

The old development broker (amqtt) accepted anyone without a password, so anything on the laptop could send any command
to the boards. It is not used any more. See docs/MQTT_SECURITY.md.
"""
import sys

from secure_broker import main

if __name__ == "__main__":
    sys.argv = [sys.argv[0], "run", *sys.argv[1:]]
    main()
