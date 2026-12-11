"""Step 2 on YOUR LAPTOP: makes the broker's passwords, topic rules and certificate for the cloud VM.

    python deploy/oracle/make_bundle.py --ip <the VM's public IP> [--folder <new empty folder>]

It writes a new setup in a folder OUTSIDE the project (default %LOCALAPPDATA%\\jarvis-data\\oracle) and then two things:
  - vm-upload.tar : only what the VM needs (topic rules, password HASHES, the broker's certificate and key, ca.crt).
                    Upload this one. Its only plain password is the house server's own (the VM needs it);
                    the boards' passwords are hashed, and the certificate authority's private key is not in it.
  - the laptop's own login files (camera-ai.env, jarvis-voice.env ...) now point at the VM's address.
logins.json (plain passwords) and ca.key never leave this laptop. Nothing is printed except file names.
Needs Mosquitto and OpenSSL on this laptop, like backend/tools/secure_broker.py.
"""
import argparse
import os
import re
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend" / "tools"))
import secure_broker as sb  # noqa: E402

VM_BROKER = """# Made by deploy/oracle/make_bundle.py. Read by Mosquitto on the VM (/etc/mosquitto/conf.d/smarthome.conf).
# Only the TLS port is open to the internet. There is no plain port at all. Nobody connects without a login, and every
# login has its own topic list (acl).
listener 8883
use_username_as_clientid true
certfile /etc/mosquitto/smarthome/server.crt
keyfile /etc/mosquitto/smarthome/server.key
tls_version tlsv1.2
max_connections 40
message_size_limit 8192

allow_anonymous false
password_file /etc/mosquitto/smarthome/passwd
acl_file /etc/mosquitto/smarthome/acl
"""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ip", required=True, help="the VM's public IP address (the certificate is made for it)")
    p.add_argument("--folder", type=Path, default=Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "jarvis-data" / "oracle")
    a = p.parse_args()
    if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", a.ip):
        sys.exit("--ip must look like 203.0.113.10")
    try:
        # DNS:<ip> as well as IP:<ip>: the ESP32's TLS library only matches a "name", Python only matches an "IP address".
        sb.prepare(a.folder, simulator=False, hostnames=("localhost", a.ip), addresses=("127.0.0.1", a.ip))
    except sb.SetupError as e:
        sys.exit(f"Error: {e}")
    (a.folder / "vm-mosquitto.conf").write_text(VM_BROKER, encoding="utf-8")
    # the server runs ON the VM and talks to the broker there; the laptop programs talk to the VM
    server_env = (a.folder / "server.env").read_text(encoding="utf-8")
    (a.folder / "server.vm.env").write_text(
        server_env.replace(f"HOME_MQTT_CA_FILE={a.folder / 'ca.crt'}", "HOME_MQTT_CA_FILE=/etc/smarthome/ca.crt"), encoding="utf-8")
    for name in ("camera-ai.env", "face-ai.env", "jarvis-voice.env"):
        f = a.folder / name
        if f.exists():
            f.write_text(f.read_text(encoding="utf-8").replace("HOME_MQTT_HOST=127.0.0.1", f"HOME_MQTT_HOST={a.ip}"), encoding="utf-8")
    tar_path = a.folder / "vm-upload.tar"
    with tarfile.open(tar_path, "w") as t:
        for name, as_name in (("acl", "acl"), ("passwd", "passwd"), ("server.crt", "server.crt"), ("server.key", "server.key"),
                              ("ca.crt", "ca.crt"), ("vm-mosquitto.conf", "smarthome.conf"), ("server.vm.env", "server.env")):
            t.add(a.folder / name, arcname=as_name)
    print(f"Done. Upload this file to the VM: {tar_path}")
    print(f"Keep these on the laptop only: logins.json, ca.key, and the .env files in {a.folder}")
    print(f"The boards need their own password from logins.json and ca.crt from the same folder (firmware/*/secrets.h).")


if __name__ == "__main__":
    main()
