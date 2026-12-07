"""
ESP32 Studio - local web server.

Run:  python server/app.py   (or double-click start.bat on Windows)
Then the editor opens at http://127.0.0.1:8766
"""
import json
import os
import re
import sys
import threading
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import blocks  # noqa: E402
import hardware  # noqa: E402
from engine import Engine  # noqa: E402

WEB = os.path.join(ROOT, "web")
EXAMPLES = os.path.join(ROOT, "examples")
PROJECTS = os.path.join(ROOT, "projects")
LOGS = os.path.join(ROOT, "logs")
for d in (PROJECTS, LOGS):
    os.makedirs(d, exist_ok=True)

ENGINE = Engine(ROOT)
VERSION = "1.0"

MIME = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml",
        ".png": "image/png", ".ico": "image/x-icon"}


def safe_name(name):
    name = re.sub(r"[^A-Za-z0-9 _.\-]", "", name).strip().strip(".")
    if not name:
        raise ValueError("invalid name")
    if not name.lower().endswith(".json"):
        name += ".json"
    return name


def list_dir(path):
    out = []
    for f in sorted(os.listdir(path)):
        if f.lower().endswith(".json"):
            try:
                with open(os.path.join(path, f), encoding="utf-8") as fh:
                    d = json.load(fh)
                out.append({"file": f, "name": d.get("name", f[:-5]), "description": d.get("description", ""),
                            "mode": d.get("settings", {}).get("mode", "")})
            except Exception:
                out.append({"file": f, "name": f[:-5], "description": "(unreadable)"})
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "ESP32Studio/" + VERSION

    def log_message(self, fmt, *args):
        pass  # keep the console quiet

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        u = urlparse(self.path)
        p = unquote(u.path)
        q = parse_qs(u.query)
        try:
            if p == "/api/blocks":
                return self._send(200, blocks.library())
            if p == "/api/devices":
                devs, info = hardware.list_devices(refresh=q.get("refresh", ["0"])[0] == "1")
                return self._send(200, {"devices": devs, "info": info, "default": hardware.default_device()})
            if p == "/api/status":
                since = int(q.get("since", ["0"])[0])
                return self._send(200, ENGINE.status(since))
            if p == "/api/examples":
                return self._send(200, list_dir(EXAMPLES))
            if p.startswith("/api/examples/"):
                f = os.path.join(EXAMPLES, safe_name(p.split("/")[-1]))
                with open(f, encoding="utf-8") as fh:
                    return self._send(200, fh.read())
            if p == "/api/projects":
                return self._send(200, list_dir(PROJECTS))
            if p.startswith("/api/projects/"):
                f = os.path.join(PROJECTS, safe_name(p.split("/")[-1]))
                with open(f, encoding="utf-8") as fh:
                    return self._send(200, fh.read())
            if p == "/api/info":
                return self._send(200, {"version": VERSION, "root": ROOT, "logs": LOGS, "projects": PROJECTS})
            # static files
            if p == "/":
                p = "/index.html"
            f = os.path.normpath(os.path.join(WEB, p.lstrip("/")))
            if not f.startswith(WEB) or not os.path.isfile(f):
                return self._send(404, {"error": "not found"})
            with open(f, "rb") as fh:
                return self._send(200, fh.read(), MIME.get(os.path.splitext(f)[1], "application/octet-stream"))
        except FileNotFoundError:
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": str(e)})

    def do_POST(self):
        p = urlparse(self.path).path
        try:
            data = self._json()
            if p == "/api/run":
                return self._send(200, ENGINE.start(data))
            if p == "/api/rename":
                name = hardware.rename_board(data["port"], data.get("name", ""))
                return self._send(200, {"ok": True, "name": name})
            if p == "/api/stop":
                ENGINE.stop()
                return self._send(200, {"ok": True})
            if p == "/api/control":
                ENGINE.control(data["id"], data["value"])
                return self._send(200, {"ok": True})
            if p == "/api/param":
                ok = ENGINE.tune(data["id"], data["name"], data["value"])
                return self._send(200, {"ok": ok})
            if p.startswith("/api/projects/"):
                name = safe_name(unquote(p.split("/")[-1]))
                with open(os.path.join(PROJECTS, name), "w", encoding="utf-8") as fh:
                    json.dump(data, fh, indent=1)
                return self._send(200, {"ok": True, "file": name})
            if p == "/api/open-folder":
                which = {"logs": LOGS, "projects": PROJECTS}.get(data.get("which"), LOGS)
                if sys.platform.startswith("win"):
                    os.startfile(which)  # noqa
                elif sys.platform == "darwin":
                    os.system(f'open "{which}"')
                else:
                    os.system(f'xdg-open "{which}" >/dev/null 2>&1 &')
                return self._send(200, {"ok": True, "path": which})
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"ok": False, "error": str(e)})


def main():
    if sys.platform.startswith("win"):
        try:  # 1 ms timer resolution for accurate Control-mode loop timing
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass
    port = int(os.environ.get("ESP32STUDIO_PORT", "8766"))
    host = "127.0.0.1"
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    url = f"http://{host}:{port}/"
    print("=" * 60)
    print(f" ESP32 Studio {VERSION}  -  visual programming for ESP32")
    print("=" * 60)
    print(" Looking for ESP32 boards ...")
    devs, info = hardware.list_devices(refresh=True)
    if not info["pyserial"]:
        print(" pyserial is missing - only the simulated board can be used.")
    for d in devs:
        print(f"   - {d['name']:12s} {d['product']}")
    for o in info.get("other_ports", []):
        print(f"   ! {o}")
    if len(devs) == 1:
        print(" No ESP32 found. Plug one in (with the ESP32 Studio firmware flashed) and")
        print(" click the board chip in the editor to search again.")
    print(f"\n Open {url} in your browser (Chrome or Edge).")
    print(" >>> KEEP THIS WINDOW OPEN while you use ESP32 Studio. <<<")
    print(" Closing it (or Ctrl+C) stops the program.\n")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        ENGINE.stop()


if __name__ == "__main__":
    main()
