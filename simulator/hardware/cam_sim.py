"""Simulation of the camera board (ESP32-CAM with an OV2640 sensor) as the laptop AI sees it.

What the AI program sees is exactly what it will see from the real board:
  - http://<ip>/stream   MJPEG video (multipart/x-mixed-replace), VGA 640x480, JPEG, about 10-12 pictures a second
  - http://<ip>/capture  one JPEG
  - home/node/cam/status on the broker, with the real board's login (cam-board), TLS and a "last will"
The ESP32-CAM is weak, and the simulation keeps its limits: ONE stream at a time (a second viewer gets "busy"), the
frame rate drops when the picture is large or Wi-Fi is slow, sensor noise rises in the dark, and the JPEG is
compressed hard (quality 12 of the camera's 4-63 scale).

The scene is a made-up room. A "visitor" can walk in: it uses the sample photo that ships with the vision library
(two real people), so the real person detector and the face recogniser have something real to look at. Nothing here
uses your webcam unless you give --source 0.

Run: python hardware/cam_sim.py --login <folder with logins.json> [--port 8081] [--control-port 8771]
"""
import argparse
import json
import socket
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

BOUNDARY = "123456789000000000000987654321"  # the one the Espressif example uses
W, H = 640, 480


def sample_visitor() -> np.ndarray | None:
    """A real photo with people in it, from the ultralytics package (not downloaded by this program)."""
    try:
        import cv2
        import ultralytics

        path = Path(ultralytics.__file__).parent / "assets" / "zidane.jpg"
        img = cv2.imread(str(path))
        if img is None:
            return None
        h, w = img.shape[:2]
        scale = H / h
        img = cv2.resize(img, (int(w * scale), H))
        x0 = max(0, (img.shape[1] - W) // 2)
        return img[:, x0:x0 + W]
    except Exception:  # noqa: BLE001
        return None


class Scene:
    """The room in front of the camera."""

    def __init__(self, source: str | None, seed: int | None = None):
        import cv2

        self.cv2 = cv2
        self.rng = np.random.default_rng(seed)
        self.visitor = sample_visitor()
        self.visitor_until = 0.0
        self.light = 1.0  # 1 = day, 0.12 = night with a small lamp
        self.cap = cv2.VideoCapture(int(source)) if source is not None and source.isdigit() else None
        yy, xx = np.mgrid[0:H, 0:W]
        room = np.zeros((H, W, 3), np.float32)
        room[:] = (170, 180, 190)
        room[int(H * 0.68):] = (95, 120, 150)          # floor
        room[:, :, 0] += (xx / W) * 14                 # light falls off to one side
        room[40:300, 440:600] = (225, 215, 200)        # window
        room[200:int(H * 0.68), 40:150] = (90, 80, 70)  # the door
        self.base = room

    def frame(self, t: float) -> np.ndarray:
        cv2 = self.cv2
        if self.cap is not None:
            ok, f = self.cap.read()
            if ok:
                return cv2.resize(f, (W, H)).astype(np.float32) * self.light
        visitor_here = self.visitor is not None and time.monotonic() < self.visitor_until
        img = (self.visitor.astype(np.float32) if visitor_here else self.base.copy())
        # a light that drifts a little, like clouds
        img *= self.light * (1.0 + 0.02 * np.sin(t / 7.0))
        return img


def ov2640(frame: np.ndarray, light: float, rng, quality: int = 12) -> bytes:
    """What the sensor and the JPEG engine do to a clean picture: gain noise, then hard JPEG compression."""
    import cv2

    gain = 1.0 / max(light, 0.08)                      # auto gain goes up in the dark...
    noise = rng.normal(0, 2.0 + 3.0 * gain, frame.shape)  # ...and so does the noise
    img = np.clip(frame * min(gain, 3.0) + noise, 0, 255).astype(np.uint8)
    q = int(np.clip(100 - (quality - 4) * 1.6, 20, 95))  # the camera's 4..63 scale, roughly, as JPEG quality
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])
    if not ok:
        raise RuntimeError("encode failed")
    return buf.tobytes()


class CamBoard:
    def __init__(self, source: str | None = None, fps: float = 11.0, max_streams: int = 1, seed: int | None = None):
        self.scene = Scene(source, seed)
        self.rng = np.random.default_rng(seed)
        self.fps = fps
        self.max_streams = max_streams
        self.streams = 0
        self.lock = threading.Lock()
        self.online = True
        self.frozen = False
        self.t0 = time.monotonic()
        self._last = b""
        self.client = None
        self.sent: list[tuple[str, str, int]] = []

    def jpeg(self) -> bytes:
        if self.frozen and self._last:
            return self._last  # a hung sensor keeps repeating the last picture
        self._last = ov2640(self.scene.frame(time.monotonic() - self.t0), self.scene.light, self.rng)
        return self._last

    # ---- MQTT: the board only says it is online -----------------------------------------------------------------

    def connect(self, login_dir: Path):
        import paho.mqtt.client as mqtt

        settings = json.loads((login_dir / "simulator.json").read_text(encoding="utf-8"))
        logins = json.loads((login_dir / "logins.json").read_text(encoding="utf-8"))
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="cam-board")
        c.username_pw_set("cam-board", logins["cam-board"])  # the real camera board's login, never printed
        c.tls_set(ca_certs=settings["ca_file"], cert_reqs=ssl.CERT_REQUIRED)
        c.will_set("home/node/cam/status", '{"online": false}', qos=1, retain=True)
        c.on_connect = lambda cl, u, f, rc, p=None: self._publish_online() if not rc.is_failure else print(f"The broker refused the cam board's login ({rc}).")
        c.reconnect_delay_set(1, 30)
        c.connect_async(settings["host"], settings["port"], keepalive=30)
        c.loop_start()
        self.client = c

    def _publish_online(self):
        if self.client and self.online:
            self.client.publish("home/node/cam/status", '{"online": true}', qos=1, retain=True)

    def go_offline(self):
        self.online = False
        if self.client:
            self.client.publish("home/node/cam/status", '{"online": false}', qos=1, retain=True)

    def go_online(self):
        self.online = True
        self._publish_online()

    def inject(self, what: str, value=None) -> str:
        if what == "visitor":
            self.scene.visitor_until = time.monotonic() + float(value or 12)
        elif what == "leave":
            self.scene.visitor_until = 0.0
        elif what == "night":
            self.scene.light = 0.12
        elif what == "day":
            self.scene.light = 1.0
        elif what == "freeze":
            self.frozen = True
        elif what == "unfreeze":
            self.frozen = False
        elif what == "offline":
            self.go_offline()
        elif what == "online":
            self.go_online()
        else:
            return f"unknown: {what}"
        return "ok"

    def close(self):
        if self.client:
            self.client.publish("home/node/cam/status", '{"online": false}', qos=1, retain=True).wait_for_publish(2)
            self.client.loop_stop()
            self.client.disconnect()


def make_handler(board: CamBoard):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            path = self.path.split("?")[0]
            if not board.online:
                self.send_error(503, "camera offline")
                return
            if path == "/capture":
                data = board.jpeg()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Disposition", "inline; filename=capture.jpg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)
            elif path == "/stream":
                with board.lock:
                    if board.streams >= board.max_streams:
                        busy = True
                    else:
                        busy = False
                        board.streams += 1
                if busy:
                    self.send_error(503, "the camera is already streaming to someone else")
                    return
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", f"multipart/x-mixed-replace;boundary={BOUNDARY}")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    while board.online:
                        start = time.monotonic()
                        data = board.jpeg()
                        self.wfile.write(f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(data)}\r\n\r\n".encode())
                        self.wfile.write(data)
                        self.wfile.write(b"\r\n")
                        # the real board is limited by the sensor, the JPEG engine and Wi-Fi: about 10-12 pictures a second
                        time.sleep(max(0.0, 1.0 / board.fps - (time.monotonic() - start)))
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
                    pass
                finally:
                    with board.lock:
                        board.streams -= 1
            else:
                self.send_error(404)

    return Handler


class Quiet(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # a viewer closing the stream is normal


def control_server(board: CamBoard, port: int) -> ThreadingHTTPServer:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj):
            body = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send({"online": board.online, "streams": board.streams, "light": board.scene.light,
                        "frozen": board.frozen, "visitor": time.monotonic() < board.scene.visitor_until})

        def do_POST(self):
            parts = self.path.split("?")[0].strip("/").split("/")
            value = self.path.split("value=")[1] if "value=" in self.path else None
            self._send({"result": board.inject(parts[1], value) if len(parts) == 2 and parts[0] == "inject" else "not found"})

    srv = Quiet(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--login", type=Path, help="the folder with logins.json and simulator.json (from secure_broker.py setup)")
    p.add_argument("--port", type=int, default=8081, help="the camera's web port (the real board uses 80)")
    p.add_argument("--control-port", type=int, default=8771)
    p.add_argument("--source", help="give 0 to use the laptop webcam as the sensor (default: the made-up room)")
    p.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to let other devices on the Wi-Fi read the picture")
    args = p.parse_args()
    board = CamBoard(args.source)
    if args.login:
        board.connect(args.login)
    srv = Quiet((args.host, args.port), make_handler(board))
    control_server(board, args.control_port)
    print(f"Camera board simulation: http://{args.host}:{args.port}/stream and /capture. Control: http://127.0.0.1:{args.control_port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        board.close()


if __name__ == "__main__":
    main()
