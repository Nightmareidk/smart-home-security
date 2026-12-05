"""Mosquitto with passwords, topic rules (ACLs) and TLS, for development on this laptop.

In PowerShell, in backend/:
    .\\.venv\\Scripts\\python.exe tools\\secure_broker.py setup     once: makes the passwords, certificates and settings
    .\\.venv\\Scripts\\python.exe tools\\secure_broker.py run       starts the broker (Ctrl+C to stop)

Everything is made in %LOCALAPPDATA%\\jarvis-data\\mqtt, outside the project, and only your Windows account can read it.
The passwords are never printed. Each program reads its own login file (see docs/MQTT_SECURITY.md).

Needs Mosquitto 2 (https://mosquitto.org, or "winget install EclipseFoundation.Mosquitto"). Its Windows service is not
used: this starts Mosquitto with these settings, on 127.0.0.1 only. The certificates are made with OpenSSL, which comes
with Git for Windows.
"""
import argparse
import getpass
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent.parent
RULES, SIMULATOR_RULES = PROJECT / "mosquitto" / "acl", PROJECT / "mosquitto" / "acl-simulator"
DEFAULT_FOLDER = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "jarvis-data" / "mqtt"

# Only for the automated tests: one user for the pretend boards in frontend/tests/browser/boards.py, which send what a
# check needs from every board, and one that may only watch the house, to see what reached it.
TEST_RULES = """
user test-boards
topic write home/env/bathroom
topic write home/plant/soil
topic write home/sensor/fire
topic write home/door/state
topic write home/door/access
topic write home/camera/event
topic write home/actuator/+/state
topic write home/node/+/status
topic read home/actuator/+/command
topic read home/door/command

user test-observer
topic read home/#

# A user whose account is removed in some tests, to check that a removed account cannot log in.
user test-removed
topic write home/camera/event
"""
# Which login file each laptop program gets. The boards' logins are only in logins.json, for the hardware team.
PROGRAMS = {"server": "home-server", "camera-ai": "camera-ai", "face-ai": "face-ai", "jarvis-voice": "jarvis-voice"}
SIMULATOR = {"plant": "sim-plant", "door": "sim-door", "cam": "sim-cam", "control": "sim-control"}


class SetupError(Exception):
    pass


def users(rules: str) -> list[str]:
    return [line.split(None, 1)[1].strip() for line in rules.splitlines() if line.startswith("user ")]


def find_mosquitto() -> Path:
    for folder in (os.environ.get("MOSQUITTO_DIR"), r"C:\Program Files\mosquitto", r"C:\Program Files (x86)\mosquitto", "/usr/sbin", "/usr/local/sbin", "/opt/homebrew/sbin"):
        if folder:
            for name in ("mosquitto.exe", "mosquitto"):
                if (Path(folder) / name).is_file():
                    return Path(folder) / name
    found = shutil.which("mosquitto")
    if found:
        return Path(found)
    raise SetupError("Mosquitto 2 is not installed. Install it with: winget install EclipseFoundation.Mosquitto")


def find_openssl() -> Path:
    found = shutil.which("openssl")
    for candidate in (found, r"C:\Program Files\Git\usr\bin\openssl.exe", r"C:\Program Files\Git\mingw64\bin\openssl.exe"):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    raise SetupError("OpenSSL was not found. It comes with Git for Windows.")


def restrict(folder: Path) -> None:
    """Only the current user may read the folder and everything in it (the passwords and the private keys)."""
    if os.name == "nt":
        who = f"{os.environ.get('USERDOMAIN', '')}\\{getpass.getuser()}".lstrip("\\")
        subprocess.run(["icacls", str(folder), "/inheritance:r", "/grant:r", f"{who}:(OI)(CI)F"], check=True, capture_output=True)
    else:
        folder.chmod(0o700)


def _openssl(openssl: Path, *args: str, cwd: Path) -> None:
    # Git's OpenSSL would otherwise turn "/CN=..." into a Windows path.
    env = {**os.environ, "MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}
    done = subprocess.run([str(openssl), *args], cwd=cwd, env=env, capture_output=True, text=True)
    if done.returncode != 0:
        raise SetupError(f"OpenSSL failed: {done.stderr.strip()[:300]}")


def make_certificates(folder: Path, hostnames: list[str], addresses: list[str], name: str = "server") -> None:
    """A certificate authority (CA) that only this setup trusts, and a certificate for the broker signed by it."""
    openssl = find_openssl()
    if not (folder / "ca.crt").exists():
        _openssl(openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.crt", "-days", "825",
                 "-subj", "/CN=JARVIS development certificate authority", "-addext", "basicConstraints=critical,CA:TRUE",
                 "-addext", "keyUsage=critical,keyCertSign,cRLSign", cwd=folder)
    names = ",".join([*(f"DNS:{h}" for h in hostnames), *(f"IP:{a}" for a in addresses)])
    (folder / f"{name}.ext").write_text(f"subjectAltName={names}\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n", encoding="ascii")
    _openssl(openssl, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}.key", "-out", f"{name}.csr", "-subj", f"/CN={hostnames[0]}", cwd=folder)
    _openssl(openssl, "x509", "-req", "-in", f"{name}.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial", "-out", f"{name}.crt",
             "-days", "825", "-extfile", f"{name}.ext", cwd=folder)
    for leftover in (f"{name}.csr", f"{name}.ext", "ca.srl"):
        (folder / leftover).unlink(missing_ok=True)


def broker_settings(folder: Path, port: int, tls_port: int, log: bool) -> str:
    def path(name: str) -> str:
        return str(folder / name).replace("\\", "/")

    return "\n".join([
        "# Made by backend/tools/secure_broker.py, for development on this laptop. Not for the real boards.",
        "# Each listener comes first, then the options that belong to it.",
        f"listener {port} 127.0.0.1",
        "use_username_as_clientid true",
        f"listener {tls_port} 127.0.0.1",
        "use_username_as_clientid true",
        f"certfile {path('server.crt')}",
        f"keyfile {path('server.key')}",
        "tls_version tlsv1.2",
        "",
        "allow_anonymous false",
        f"password_file {path('passwd')}",
        f"acl_file {path('acl')}",
        "persistence false",
        *([f"log_dest file {path('broker.log')}", "log_type error", "log_type warning", "log_type notice", "log_type information"] if log else []),
        "",
    ])


def login_file(user: str, password: str, port: int, ca: Path) -> str:
    """The settings of one laptop program, with TLS. Read with Import-MqttLogin (docs/MQTT_SECURITY.md)."""
    return "\n".join([
        "HOME_MQTT_HOST=127.0.0.1",  # in the certificate. "localhost" also works, but Windows first tries ::1 for 2 seconds
        f"HOME_MQTT_PORT={port}",
        "HOME_MQTT_TLS=true",
        f"HOME_MQTT_CA_FILE={ca}",
        f"HOME_MQTT_USERNAME={user}",
        f"HOME_MQTT_PASSWORD={password}",
        "",
    ])


def prepare(folder: Path, port: int = 1883, tls_port: int = 8883, *, simulator: bool = True, test: bool = False,
            without: tuple[str, ...] = (), hostnames: tuple[str, ...] = ("localhost",), addresses: tuple[str, ...] = ("127.0.0.1",),
            log: bool = True) -> dict:
    """Makes a new setup in an empty folder. Never changes an existing one."""
    folder = Path(folder)
    if folder.exists() and any(folder.iterdir()):
        raise SetupError(f"{folder} already has files in it, and this never changes an existing setup.")
    if " " in str(folder):
        raise SetupError(f"{folder} has a space in it, which the broker settings cannot use.")
    mosquitto = find_mosquitto()
    folder.mkdir(parents=True, exist_ok=True)
    restrict(folder)

    rules = RULES.read_text(encoding="utf-8")
    if simulator:
        rules += "\n" + SIMULATOR_RULES.read_text(encoding="utf-8")
    if test:
        rules += TEST_RULES
    (folder / "acl").write_text(rules, encoding="utf-8")

    # A long random password for each user. "without" leaves a user out, as if its account was removed.
    logins = {user: secrets.token_urlsafe(24) for user in users(rules) if user not in without}
    (folder / "passwd").write_text("".join(f"{user}:{password}\n" for user, password in logins.items()), encoding="utf-8")
    passwd = mosquitto.with_name("mosquitto_passwd.exe" if mosquitto.suffix == ".exe" else "mosquitto_passwd")
    done = subprocess.run([str(passwd), "-U", str(folder / "passwd")], capture_output=True, text=True)  # hashes them in place
    if done.returncode != 0 or any(f":{password}\n" in (folder / "passwd").read_text(encoding="utf-8") for password in logins.values()):
        raise SetupError("mosquitto_passwd could not hash the password file.")

    make_certificates(folder, list(hostnames), list(addresses))
    (folder / "mosquitto.conf").write_text(broker_settings(folder, port, tls_port, log), encoding="utf-8")
    (folder / "logins.json").write_text(json.dumps(logins, indent=2), encoding="utf-8")
    ca = folder / "ca.crt"
    for program, user in PROGRAMS.items():
        if user in logins:
            (folder / f"{program}.env").write_text(login_file(user, logins[user], tls_port, ca), encoding="utf-8")
    if simulator:
        sim = {"host": "127.0.0.1", "port": tls_port, "tls": True, "ca_file": str(ca),
               **{board: {"username": user, "password": logins.get(user, "")} for board, user in SIMULATOR.items()}}
        (folder / "simulator.json").write_text(json.dumps(sim, indent=2), encoding="utf-8")
    return {"folder": str(folder), "mosquitto": str(mosquitto), "port": port, "tls_port": tls_port, "ca": str(ca)}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["setup", "run", "where"])
    p.add_argument("--folder", type=Path, default=DEFAULT_FOLDER)
    p.add_argument("--port", type=int, default=1883, help="without TLS, 127.0.0.1 only (default 1883)")
    p.add_argument("--tls-port", type=int, default=8883, help="with TLS, 127.0.0.1 only (default 8883)")
    p.add_argument("--hostname", action="append", default=[], help="another name in the broker's certificate")
    p.add_argument("--test", action="store_true", help="add the users of the automated tests")
    args = p.parse_args()
    try:
        if args.command == "where":
            print(find_mosquitto())
        elif args.command == "setup":
            made = prepare(args.folder, args.port, args.tls_port, test=args.test, hostnames=("localhost", *args.hostname))
            print(f"Made a new setup in {made['folder']}. Only your Windows account can read it. No password was shown.")
        else:
            conf = args.folder / "mosquitto.conf"
            if not conf.exists():
                raise SetupError(f"There is no setup in {args.folder}. Run this first:  python tools/secure_broker.py setup")
            print(f"Mosquitto with passwords and topic rules, on 127.0.0.1. Its log is {args.folder / 'broker.log'}. Ctrl+C to stop.")
            sys.exit(subprocess.run([str(find_mosquitto()), "-c", str(conf)]).returncode)
    except SetupError as e:
        sys.exit(f"Error: {e}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
