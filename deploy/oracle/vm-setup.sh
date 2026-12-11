#!/usr/bin/env bash
# Step 3 ON THE VM (Ubuntu 22.04 or 24.04), as a normal user with sudo:   bash vm-setup.sh
# Needs in the same folder: vm-upload.tar (from make_bundle.py) and backend.tar (from "git archive", see README).
# NOT TESTED on a real Oracle VM yet. Read it first, and keep your SSH session open until step 4 works.
set -euo pipefail
cd "$(dirname "$0")"
[ -f vm-upload.tar ] && [ -f backend.tar ] || { echo "vm-upload.tar and backend.tar must be next to this script"; exit 1; }

sudo apt-get update -y
sudo apt-get install -y mosquitto python3-venv python3-pip ufw curl

# ---- the broker -------------------------------------------------------------------------------------------------
sudo mkdir -p /etc/mosquitto/smarthome /etc/smarthome
sudo tar -xf vm-upload.tar -C /etc/mosquitto/smarthome acl passwd server.crt server.key ca.crt
sudo tar -xf vm-upload.tar -C /etc/smarthome ca.crt server.env
sudo mv /etc/mosquitto/smarthome/smarthome.conf /etc/mosquitto/conf.d/smarthome.conf 2>/dev/null || \
  sudo tar -xf vm-upload.tar -O smarthome.conf | sudo tee /etc/mosquitto/conf.d/smarthome.conf >/dev/null
sudo chown -R mosquitto:mosquitto /etc/mosquitto/smarthome
sudo chmod 700 /etc/mosquitto/smarthome
sudo chmod 600 /etc/mosquitto/smarthome/passwd /etc/mosquitto/smarthome/server.key
sudo systemctl enable --now mosquitto
sudo systemctl restart mosquitto

# ---- the house server -------------------------------------------------------------------------------------------
id smarthome >/dev/null 2>&1 || sudo useradd --system --home /opt/smarthome --shell /usr/sbin/nologin smarthome
sudo mkdir -p /opt/smarthome /var/lib/smarthome
sudo tar -xf backend.tar -C /opt/smarthome
sudo python3 -m venv /opt/smarthome/venv
sudo /opt/smarthome/venv/bin/pip install -q -r /opt/smarthome/backend/requirements.txt

# its settings: the MQTT login from the bundle + a NEW random app token + production mode (needs a token and a login)
if [ ! -f /etc/smarthome/backend.env ]; then
  TOKEN="$(openssl rand -base64 36 | tr -d '/+=\n')"
  { cat /etc/smarthome/server.env
    echo "HOME_ENV=prod"
    echo "HOME_API_TOKEN=$TOKEN"
    echo "HOME_DB_PATH=/var/lib/smarthome/home.db"
    echo "HOME_LLM_ENABLED=false"
    echo "HOME_CORS_ORIGINS=[]"; } | sudo tee /etc/smarthome/backend.env >/dev/null
fi
sudo rm -f /etc/smarthome/server.env
sudo chown root:smarthome /etc/smarthome/backend.env /etc/smarthome/ca.crt
sudo chmod 640 /etc/smarthome/backend.env
sudo chown -R smarthome:smarthome /var/lib/smarthome /opt/smarthome

sudo tee /etc/systemd/system/smarthome.service >/dev/null <<'UNIT'
[Unit]
Description=Smart home house server
After=network-online.target mosquitto.service
Wants=network-online.target

[Service]
User=smarthome
Group=smarthome
WorkingDirectory=/opt/smarthome/backend
EnvironmentFile=/etc/smarthome/backend.env
ExecStart=/opt/smarthome/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=/var/lib/smarthome

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now smarthome

# ---- Tailscale: the app reaches the server ONLY through it --------------------------------------------------------
curl -fsSL https://tailscale.com/install.sh | sh
echo "Now run:  sudo tailscale up     (open the link it prints and sign in with the SAME account as your laptop)"

# ---- firewall: SSH and the broker are public. The server (8000) is reachable only through Tailscale ----------------
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp
sudo ufw allow 8883/tcp
sudo ufw allow in on tailscale0 to any port 8000 proto tcp
sudo ufw --force enable
sudo ufw status verbose
echo
echo "Done. Check:  systemctl status mosquitto smarthome   and   curl http://127.0.0.1:8000/api/health"
echo "The app token is in /etc/smarthome/backend.env (HOME_API_TOKEN). Read it yourself with sudo, do not paste it in chat."
