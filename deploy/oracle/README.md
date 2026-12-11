# Cloud server on Oracle Always Free (with Tailscale for the app)

**Not tested on a real VM yet.** Everything here was written without access to one. Go slowly, and keep your SSH window open.

What runs where:

| On the Oracle VM | On your laptop |
|---|---|
| Mosquitto broker (TLS, logins, topic rules), the house server, the database | Camera AI, Jarvis voice, Ollama (when the laptop is on) |

The boards at home and the laptop programs connect OUT to the VM on port 8883. The phone app talks to the server only through
**Tailscale** (the server's port 8000 is not open to the internet).

## Steps

1. **You: make the VM** (cloud.oracle.com, your own account). Ubuntu 24.04, shape `VM.Standard.A1.Flex` (Arm, free) with 1 OCPU and 6 GB,
   or `VM.Standard.E2.1.Micro` (free, 1 GB) if Arm is out of stock. Give it a public IP and add your SSH key.
   In the VM's network **Security List**, allow ingress only for TCP **22** and TCP **8883**. Never 8000 or 1883.
2. **Laptop:** `python deploy/oracle/make_bundle.py --ip <VM public IP>` (uses the project's backend Python). It makes `vm-upload.tar`.
3. **Laptop:** `git archive --format=tar -o backend.tar HEAD backend` then upload both files and the script:
   `scp vm-upload.tar backend.tar deploy/oracle/vm-setup.sh ubuntu@<VM IP>:~/`
4. **VM:** `bash vm-setup.sh`, then `sudo tailscale up` and sign in with the same account as your laptop.
5. **Check on the VM:** `systemctl status mosquitto smarthome` and `curl http://127.0.0.1:8000/api/health`.
6. **Phone / laptop:** in the app's Settings use `http://<the VM's Tailscale address>:8000`. The token is the line `HOME_API_TOKEN=`
   in `/etc/smarthome/backend.env` on the VM (`sudo grep HOME_API_TOKEN /etc/smarthome/backend.env`).
7. **Boards and laptop programs:** the broker address is the VM's public IP, port 8883. Each board's password is in `logins.json`
   in the folder `make_bundle.py` made (outside the project). Put `ca.crt` from that folder into the board's `secrets.h`.

## Safe by design, and what is still weak
- Only SSH and the TLS broker are public. No login, no connection. Each login may only use its own topics.
- The server needs Tailscale, so the door API is not on the public internet. The token is still ONE shared token over plain HTTP
  inside Tailscale's encrypted tunnel. Share the VM with people you trust only.
- The home internet must work for the boards to reach the broker. The door still opens by fingerprint and keypad without it.
- The VM has no camera and no Ollama: Jarvis there uses its built-in rules (or the cloud AI if you turn it on).
- A fail2ban for SSH and automatic security updates (`unattended-upgrades`) are worth adding. Not done here.
- Oracle can stop Always Free VMs that stay idle for long, so keep it in use.
