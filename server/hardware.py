"""
ESP32 Studio - hardware layer.

Two kinds of boards:
  * Real ESP32 boards on USB, running the ESP32 Studio firmware (firmware/ESP32Studio).
    They are found automatically on the serial (COM) ports.
  * A built-in simulated ESP32 DevKit ("SIM-ESP32") so diagrams can be built and
    tested without hardware. It is wired like this:
        DAC GPIO25 -> GPIO34                     (wire; without DAC25, GPIO34 reads a
                                                  potentiometer turned slowly back and forth)
        DAC GPIO26 -> RC low-pass, tau 100 ms -> GPIO35   (10 kOhm + 10 uF)
        PWM GPIO23 -> RC low-pass, tau 100 ms -> GPIO32   (10 kOhm + 10 uF)
        GPIO16 -> GPIO17, GPIO18 -> GPIO19       (jumper wires)
        GPIO0 = BOOT button (reads 1), touch pads are "touched" for 1 s every 5 s,
        an HC-SR04 sees a target moving between 10 and 50 cm.

A Session is opened for each run. Hardware blocks declare what they need
(Requirements); the session configures the boards and exchanges values once
per step (Control mode) or per frame (Stream mode).

Inputs (ctx.hin) and outputs (ctx.hout) are keyed by (device, kind, pin):
  inputs : adc, di, touch, sonar (pin = trig), freq, count, temp (pin 0)
  outputs: do, dac (volts), pwm (duty 0..1), pwmf (Hz), servo (deg), rgb ((r,g,b) 0..1)
"""
import collections
import re
import struct
import threading
import time

import numpy as np

try:
    import serial
    import serial.tools.list_ports
    HAVE_SERIAL = True
    SERIAL_ERROR = ""
except Exception as e:  # pyserial missing
    HAVE_SERIAL = False
    SERIAL_ERROR = str(e)

SIM_NAME = "SIM-ESP32"
BAUD = 921600
FW_EXPECTED = 1
VREF = 3.3

# USB vendor ids of the usual ESP32 USB chips: Silicon Labs CP210x, WCH CH34x/CH9102,
# FTDI, Espressif native USB.
KNOWN_VIDS = {0x10C4: "CP210x", 0x1A86: "CH34x", 0x0403: "FTDI", 0x303A: "Espressif USB"}


class HwError(Exception):
    def __init__(self, msg, block=None):
        super().__init__(msg)
        self.block = block


# ---------------------------------------------------------------------------
#                       Pin capabilities of each chip family
# ---------------------------------------------------------------------------
def _r(a, b):
    return set(range(a, b + 1))


FAMILIES = {
    "esp32": dict(
        label="ESP32",
        gpio=_r(0, 5) | _r(12, 19) | _r(21, 23) | _r(25, 27) | _r(32, 39),
        input_only=_r(34, 39), adc=_r(32, 39) | {0, 2, 4, 12, 13, 14, 15, 25, 26, 27},
        dac={25, 26}, touch={0, 2, 4, 12, 13, 14, 15, 27, 32, 33},
        reserved={1: "UART TX (USB serial)", 3: "UART RX (USB serial)"},
        strapping={0, 2, 5, 12, 15}, max_pwm=8, adc_rate=16000),
    "esp32s2": dict(
        label="ESP32-S2",
        gpio=_r(0, 21) | _r(33, 46), input_only={46}, adc=_r(1, 20), dac={17, 18}, touch=_r(1, 14),
        reserved={19: "USB D-", 20: "USB D+", 43: "UART TX", 44: "UART RX"},
        strapping={0, 45, 46}, max_pwm=4, adc_rate=16000),
    "esp32s3": dict(
        label="ESP32-S3",
        gpio=_r(0, 21) | _r(35, 48), input_only=set(), adc=_r(1, 20), dac=set(), touch=_r(1, 14),
        reserved={19: "USB D-", 20: "USB D+", 43: "UART TX", 44: "UART RX"},
        strapping={0, 3, 45, 46}, max_pwm=4, adc_rate=16000),
    "esp32c3": dict(
        label="ESP32-C3",
        gpio=_r(0, 10) | _r(18, 21), input_only=set(), adc=_r(0, 4), dac=set(), touch=set(),
        reserved={18: "USB D-", 19: "USB D+", 20: "UART RX", 21: "UART TX"},
        strapping={2, 8, 9}, max_pwm=3, adc_rate=15000),
    "esp32c6": dict(
        label="ESP32-C6",
        gpio=_r(0, 23), input_only=set(), adc=_r(0, 6), dac=set(), touch=set(),
        reserved={12: "USB D-", 13: "USB D+", 16: "UART TX", 17: "UART RX"},
        strapping={8, 9, 15}, max_pwm=3, adc_rate=15000),
}


def family_of(model):
    m = (model or "").upper().replace("_", "-")
    for key, tag in (("esp32s3", "S3"), ("esp32s2", "S2"), ("esp32c3", "C3"), ("esp32c6", "C6")):
        if re.search(r"ESP32-?" + tag, m):
            return key
    return "esp32"


INPUT_KINDS = ("adc", "di", "touch", "sonar", "freq", "temp")
OUTPUT_KINDS = ("do", "dac", "pwm", "servo", "rgb")
KIND_NAMES = {"adc": "Analog Input", "di": "Digital Input", "touch": "Touch Input", "sonar": "Ultrasonic",
              "freq": "Frequency Counter", "temp": "Chip Temperature", "do": "Digital Output",
              "dac": "Analog Output (DAC)", "pwm": "PWM Output", "servo": "Servo", "rgb": "RGB LED"}


def check_item(fam_key, it):
    """Return an error message if the item can't work on this chip family, else None."""
    F = FAMILIES[fam_key]
    k = it["kind"]
    if k == "dac" and not F["dac"]:
        return (f"The {F['label']} has no DAC. Use a PWM Output with an RC filter "
                f"(e.g. 10 kOhm + 10 uF) to make an analog voltage.")
    if k == "touch" and not F["touch"]:
        return f"The {F['label']} has no capacitive touch sensor"
    pins = []
    if k != "temp":
        pins.append(("pin", it["pin"]))
    if k == "sonar":
        pins.append(("echo pin", it["echo"]))
    for what, p in pins:
        if p not in F["gpio"]:
            if k == "rgb":
                return (f"GPIO{p} does not exist on the {F['label']}. The on-board RGB LED is GPIO48 on ESP32-S3 "
                        f"and GPIO8 on ESP32-C3/C6 DevKits; the original ESP32 DevKit has none - wire a WS2812 "
                        f"to a free pin and set it in the block.")
            return f"GPIO{p} does not exist (or is used by the flash memory) on the {F['label']}"
        if p in F["reserved"]:
            return f"GPIO{p} is the {F['reserved'][p]} pin on the {F['label']} - pick another pin"
    p = it.get("pin")
    if k in ("do", "pwm", "servo", "rgb") or (k == "sonar"):
        if p in F["input_only"]:
            return f"GPIO{p} is input-only on the {F['label']} - it can't drive an output"
    if k == "adc" and p not in F["adc"]:
        return (f"GPIO{p} has no ADC on the {F['label']}. Analog pins: " + ", ".join(map(str, sorted(F["adc"]))))
    if k == "dac":
        if not F["dac"]:
            return (f"The {F['label']} has no DAC. Use a PWM Output with an RC filter "
                    f"(e.g. 10 kOhm + 10 uF) to make an analog voltage.")
        if p not in F["dac"]:
            return f"DAC pins on the {F['label']} are GPIO" + " and GPIO".join(map(str, sorted(F["dac"])))
    if k == "touch":
        if not F["touch"]:
            return f"The {F['label']} has no capacitive touch sensor"
        if p not in F["touch"]:
            return f"Touch pins on the {F['label']}: GPIO" + ", ".join(map(str, sorted(F["touch"])))
    return None


# ---------------------------------------------------------------------------
#                               Requirements
# ---------------------------------------------------------------------------
class Requirements:
    """Hardware items per device, in the order the blocks asked for them."""

    def __init__(self):
        self.items = collections.OrderedDict()   # dev -> list of item dicts (with 'block')
        self.pinuse = collections.defaultdict(dict)   # dev -> pin -> (kind, sig, block)

    def add(self, dev, item, block):
        it = dict(item)
        it["block"] = block
        k = it["kind"]
        lst = self.items.setdefault(dev, [])
        pins = [] if k == "temp" else [it["pin"]] + ([it["echo"]] if k == "sonar" else [])
        sig = tuple(sorted((a, b) for a, b in it.items() if a not in ("block", "kind")))
        for p in pins:
            prev = self.pinuse[dev].get(p)
            if prev:
                pk, psig, pb = prev
                if pk == k and psig == sig and k in INPUT_KINDS:
                    return  # the same input read by two blocks: share it
                raise HwError(f"{dev} GPIO{p} is already used by another block ({KIND_NAMES.get(pk, pk)})", block)
        if k == "temp" and any(x["kind"] == "temp" for x in lst):
            return
        for p in pins:
            self.pinuse[dev][p] = (k, sig, block)
        lst.append(it)

    def devices(self):
        return list(self.items)


# ---------------------------------------------------------------------------
#                       Board discovery (serial ports)
# ---------------------------------------------------------------------------
_lock = threading.Lock()
_boards = collections.OrderedDict()   # port -> info dict
_others = {}                          # port -> description (no firmware answer)
_in_use = set()                       # ports held by a running session
_scanned = False


def _open(port, vid, timeout=0.2):
    s = serial.Serial()
    s.port = port
    s.baudrate = BAUD
    s.timeout = timeout
    s.write_timeout = 2.0
    # Boards with a USB-UART chip use DTR/RTS for auto-reset/boot mode: keep both released
    # so opening the port doesn't reset the board. Native-USB chips need DTR to talk.
    native = vid == 0x303A
    s.dtr = native
    s.rts = False
    s.open()
    return s


def _parse_info(line):
    info = {}
    for tok in line.split()[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            info[k] = v
    return info


def _probe(port, vid, desc):
    try:
        s = _open(port, vid, timeout=0.05)
    except Exception as e:
        msg = str(e)
        if "denied" in msg.lower() or "busy" in msg.lower() or "PermissionError" in msg:
            return None, f"{port} is open in another program (Arduino Serial Monitor?)"
        return None, f"{port}: {msg[:120]}"
    try:
        deadline = time.time() + 2.6
        buf = b""
        sent = 0
        last_send = 0
        while time.time() < deadline:
            if sent < 3 and time.time() - last_send > 0.7:
                s.write(b"\n?\n")
                sent += 1
                last_send = time.time()
            buf += s.read(512)
            for ln in buf.split(b"\n"):
                if ln.startswith(b"ESP32STUDIO fw="):
                    info = _parse_info(ln.decode("ascii", "replace").strip())
                    return info, None
            if len(buf) > 20000:
                buf = buf[-2000:]
        return None, f"{port} ({desc}): no ESP32 Studio firmware answered"
    finally:
        try:
            s.close()
        except Exception:
            pass


def _candidate_ports():
    out = []
    import os
    for extra in filter(None, os.environ.get("ESP32STUDIO_EXTRA_PORTS", "").split(os.pathsep)):
        out.append((extra, 0, "extra port"))
    for p in serial.tools.list_ports.comports():
        vid = p.vid or 0
        hwid = (p.hwid or "").lower()
        desc = p.description or p.device
        if vid in KNOWN_VIDS or ("usb" in hwid and vid):
            out.append((p.device, vid, desc))
    return out


def scan(force=True):
    """Find boards running the ESP32 Studio firmware. Slow (up to ~3 s) - call on demand."""
    global _scanned
    if not HAVE_SERIAL:
        _scanned = True
        return
    ports = _candidate_ports()
    present = {p for p, _, _ in ports}
    results = {}

    def work(port, vid, desc):
        results[port] = _probe(port, vid, desc) + (vid, desc)

    threads = []
    with _lock:
        for port in list(_boards):
            if port not in present and port not in _in_use:
                del _boards[port]
        for port in list(_others):
            if port not in present:
                del _others[port]
        for port, vid, desc in ports:
            if port in _in_use:
                continue
            if not force and port in _boards:
                continue
            t = threading.Thread(target=work, args=(port, vid, desc), daemon=True)
            threads.append(t)
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=4)
    with _lock:
        for port, (info, err, vid, desc) in results.items():
            if info:
                fam = family_of(info.get("model"))
                name = info.get("name", "-")
                _boards[port] = {
                    "port": port, "vid": vid, "usb": desc, "model": info.get("model", "?"), "family": fam,
                    "fw": int(info.get("fw", "0") or 0), "mac": info.get("mac", ""),
                    "label": name if name and name != "-" else "",
                    "native_usb": info.get("usb") == "1" or vid == 0x303A,
                }
                _others.pop(port, None)
            else:
                _boards.pop(port, None)
                _others[port] = err
        _scanned = True


def _display_name(b):
    return b["label"] or b["port"]


def list_devices(refresh=False):
    """Return (devices, info). Real boards first, then the simulator."""
    if refresh or not _scanned:
        scan(force=refresh)
    devs = []
    with _lock:
        for b in _boards.values():
            F = FAMILIES[b["family"]]
            prod = f"{F['label']} ({b['model']}) on {b['port']}"
            if b["fw"] != FW_EXPECTED:
                prod += f" - firmware v{b['fw']}, please re-flash v{FW_EXPECTED}"
            devs.append({"name": _display_name(b), "port": b["port"], "product": prod, "simulated": False,
                         "serial": b["mac"], "family": b["family"], "builtin_sim": False,
                         "label": b["label"], "busy": b["port"] in _in_use})
        others = list(_others.values())
    devs.append({"name": SIM_NAME, "port": "", "product": "Simulated ESP32 DevKit (built-in)", "simulated": True,
                 "serial": "", "family": "esp32", "builtin_sim": True, "label": "", "busy": False})
    info = {"pyserial": HAVE_SERIAL, "error": SERIAL_ERROR, "other_ports": others}
    return devs, info


def default_device():
    devs, _ = list_devices()
    for d in devs:
        if not d["builtin_sim"]:
            return d["name"]
    return SIM_NAME


def find_board(name):
    with _lock:
        for b in _boards.values():
            if name in (b["port"], b["label"], _display_name(b)):
                return dict(b)
        for b in _boards.values():
            if name.lower() in (b["port"].lower(), b["label"].lower()):
                return dict(b)
    return None


def rename_board(port, name):
    name = re.sub(r"[^A-Za-z0-9_\-]", "", name or "")[:24]
    with _lock:
        b = _boards.get(port)
        if b is None:
            raise HwError(f"No board on {port}")
        if port in _in_use:
            raise HwError("Stop the running diagram first")
    s = _open(port, b["vid"], timeout=0.3)
    try:
        s.write(b"\nN " + name.encode() + b"\n")
        t0 = time.time()
        while time.time() - t0 < 2:
            ln = s.readline().strip()
            if ln == b"OK":
                with _lock:
                    b["label"] = name
                return name
        raise HwError("The board did not confirm the new name")
    finally:
        s.close()


# ---------------------------------------------------------------------------
#                                Simulator
# ---------------------------------------------------------------------------
class SimBoard:
    """Simulated ESP32 DevKit with the loop-back wiring described at the top of this file."""

    def __init__(self, name, items, fs, N, mode):
        self.name, self.fs, self.N, self.mode = name, fs, N, mode
        for it in items:
            if it["kind"] == "rgb":
                continue  # the simulator accepts the RGB-LED pins of any DevKit (48, 38, 8 ...)
            err = check_item("esp32", it)
            if err:
                raise HwError(f"{name}: {err}", it["block"])
        self.items = items
        self.ins = [it for it in items if it["kind"] in INPUT_KINDS]
        self.outs = [it for it in items if it["kind"] in OUTPUT_KINDS]
        self.has_dac25 = any(it["kind"] == "dac" and it["pin"] == 25 for it in self.outs)
        self.rng = np.random.default_rng()
        delay = 2 if mode == "stream" else 1
        self.dacq = {p: collections.deque([np.zeros(N)] * delay) for p in (25, 26)}
        self.level = collections.defaultdict(float)     # digital output levels
        self.pwm = {}                                    # pin -> (freq, duty)
        self.a = float(np.exp(-1.0 / (fs * 0.100)))
        self.rc35 = self.rc32 = 0.0
        self.t = 0.0
        self.counts = collections.defaultdict(float)
        self.prev_lvl = collections.defaultdict(float)
        self.last_edge = {}
        self.period = {}

    def start(self):
        pass

    def _rc(self, y, src):
        out = np.empty(self.N)
        a = self.a
        for i in range(self.N):
            y = a * y + (1 - a) * src[i]
            out[i] = y
        return out, y

    def read(self, hin):
        N, dt = self.N, 1.0 / self.fs
        t = self.t + np.arange(N) * dt
        dac = {p: (self.dacq[p].popleft() if self.dacq[p] else np.zeros(N)) for p in self.dacq}
        rc35, self.rc35 = self._rc(self.rc35, dac[26])
        f, d = self.pwm.get(23, (0, self.level[23]))
        rc32, self.rc32 = self._rc(self.rc32, np.full(N, VREF * d))
        noise = lambda: self.rng.normal(0, 0.003, N)  # noqa: E731
        for it in self.ins:
            k, p = it["kind"], it.get("pin")
            key = (self.name, k, p if k != "temp" else 0)
            if k == "adc":
                if p == 34 and not self.has_dac25:
                    v = 1.65 + 1.3 * np.sin(2 * np.pi * t / 20.0)   # a slowly turned potentiometer
                else:
                    v = {34: dac[25], 35: rc35, 32: rc32}.get(p, np.full(N, 0.08))
                hin[key] = np.round(np.clip(v + noise(), 0, 3.1), 3)
            elif k == "di":
                hin[key] = self._digital(p, it.get("pull", 0), t)
            elif k == "touch":
                touched = ((t % 5.0) > 4.0)
                hin[key] = np.where(touched, 22.0, 70.0) + np.round(self.rng.normal(0, 1, N))
            elif k == "sonar":
                hin[key] = np.full(N, round(30 + 20 * np.sin(2 * np.pi * t[-1] / 8.0), 1))
            elif k == "freq":
                hz, cnt = self._freq(p, t[-1] + dt)
                hin[key] = np.full(N, hz)
                hin[(self.name, "count", p)] = np.full(N, cnt)
            elif k == "temp":
                hin[key] = np.full(N, round(45.0 + self.rng.normal(0, 0.3), 1))
        self.t += N * dt

    def _digital(self, p, pull, t):
        src = {17: 16, 19: 18}.get(p)
        if src is not None and src in self.pwm:
            f, d = self.pwm[src]
            return ((t * f) % 1.0 < d).astype(float)
        if src is not None and src in self.level:
            return np.full(len(t), float(self.level[src]))
        if p == 0:
            return np.ones(len(t))
        return np.full(len(t), 1.0 if pull == 1 else 0.0)

    def _freq(self, p, now):
        src = {17: 16, 19: 18}.get(p)
        dt = self.N / self.fs
        if src in self.pwm:
            f, d = self.pwm[src]
            if 0 < d < 1:
                self.counts[p] += f * dt
                return f, int(self.counts[p])
            return 0.0, int(self.counts[p])
        if src in self.level:
            lv = self.level[src]
            if lv > 0.5 and self.prev_lvl[p] <= 0.5:
                self.counts[p] += 1
                if p in self.last_edge:
                    self.period[p] = now - self.last_edge[p]
                self.last_edge[p] = now
            self.prev_lvl[p] = lv
            per = self.period.get(p)
            if per and now - self.last_edge[p] < 2 * per + 0.1:
                return 1.0 / per, int(self.counts[p])
            return 0.0, int(self.counts[p])
        return 0.0, int(self.counts[p])

    def write(self, hout):
        for p in self.dacq:
            v = hout.get((self.name, "dac", p))
            self.dacq[p].append(np.zeros(self.N) if v is None else np.asarray(v, dtype=float) * 1.0)
        for it in self.outs:
            k, p = it["kind"], it["pin"]
            if k == "do":
                v = hout.get((self.name, "do", p))
                if v is not None:
                    self.level[p] = 1.0 if v else 0.0
            elif k == "pwm":
                d = hout.get((self.name, "pwm", p))
                f = hout.get((self.name, "pwmf", p)) or it["freq"]
                old = self.pwm.get(p, (it["freq"], 0.0))
                self.pwm[p] = (float(f), old[1] if d is None else float(d))

    def paces(self):
        return False

    def close(self):
        pass


# ---------------------------------------------------------------------------
#                       Real board on a serial port
# ---------------------------------------------------------------------------
class SerialBoard:
    def __init__(self, name, board, items, fs, N, mode):
        self.name, self.fs, self.N, self.mode = name, fs, N, mode
        self.board = board
        self.port = board["port"]
        fam = board["family"]
        F = FAMILIES[fam]
        self.F = F
        if board["fw"] != FW_EXPECTED:
            raise HwError(f"{name} runs ESP32 Studio firmware v{board['fw']}; this app needs v{FW_EXPECTED}. "
                          f"Flash firmware/ESP32Studio/ESP32Studio.ino again.")
        for it in items:
            err = check_item(fam, it)
            if err:
                raise HwError(f"{name}: {err}", it["block"])
        self.ins = [it for it in items if it["kind"] in INPUT_KINDS]
        self.outs = [it for it in items if it["kind"] in OUTPUT_KINDS]
        npwm = sum(1 for it in self.outs if it["kind"] in ("pwm", "servo"))
        if npwm > F["max_pwm"]:
            raise HwError(f"{name}: the {F['label']} supports at most {F['max_pwm']} PWM/Servo outputs in one diagram")
        self.adc = [it for it in self.ins if it["kind"] == "adc"]
        self.di = [it for it in self.ins if it["kind"] == "di"]
        self.slow = [it for it in self.ins if it["kind"] in ("touch", "sonar", "freq", "temp")]
        self.dac = [it for it in self.outs if it["kind"] == "dac"]
        if mode == "stream":
            if fs > 10000:
                raise HwError(f"{name}: Stream mode on a real ESP32 goes up to 10000 Hz "
                              f"(measured limit of its ADC with calibrated readings)")
            nadc = max(1, len(self.adc))
            if fs * nadc > F["adc_rate"]:
                raise HwError(f"{name}: too fast for the ESP32 ADC - {len(self.adc)} analog input(s) x {fs:g} Hz. "
                              f"Keep (number of analog inputs) x (rate) at or below {F['adc_rate']} samples/s, "
                              f"e.g. 1 input at 10 kHz or 2 inputs at 8 kHz.")
            bps = 2 * len(self.adc) + (4 if self.di else 0)
            if not board.get("native_usb") and fs * (bps + 1) > 75000:
                raise HwError(f"{name}: {fs:g} Hz is more data than the USB-serial link carries "
                              f"(~75 kB/s). Lower the rate or use fewer inputs.")
            if 10 + N * bps + 8 * len(self.slow) + 1 > 8192:
                raise HwError(f"{name}: frame of {N} samples is too large for the board - use a smaller Frame")
            if N > 4000:
                raise HwError(f"{name}: frame must be at most 4000 samples")
        self.last_w = None
        self.last_w_t = 0.0
        self.pwmf = {}
        self.rxbuf = b""
        self.warned = set()
        self.frames = 0
        self.lost = 0
        with _lock:
            if self.port in _in_use:
                raise HwError(f"{name} ({self.port}) is already in use")
            _in_use.add(self.port)
        try:
            self.s = _open(self.port, board["vid"], timeout=1.0)
        except Exception as e:
            with _lock:
                _in_use.discard(self.port)
            raise HwError(f"Can't open {self.port} for {name}: {e}. Close the Arduino Serial Monitor "
                          f"or any other program using the port.")
        try:
            self._sync()
            self._configure()
        except Exception:
            self.close()
            raise

    # -------------------------------------------------------------- low level
    def _readline(self, timeout=1.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            i = self.rxbuf.find(b"\n")
            if i >= 0:
                ln, self.rxbuf = self.rxbuf[:i], self.rxbuf[i + 1:]
                return ln.strip().decode("ascii", "replace")
            chunk = self.s.read(max(1, self.s.in_waiting))
            self.rxbuf += chunk
        return None

    def _cmd(self, c, timeout=1.5):
        self.s.write((c + "\n").encode())
        t0 = time.time()
        while time.time() - t0 < timeout:
            ln = self._readline(timeout - (time.time() - t0))
            if ln is None:
                break
            if ln == "OK" or ln.startswith("OK ") or ln.startswith("ERR"):
                return ln
        raise HwError(f"{self.name} ({self.port}) did not answer '{c.split()[0]}' - unplug and replug the board")

    def _sync(self):
        # Some USB-serial drivers pulse the reset lines when the port opens, so the board may be
        # rebooting right now: retry until it answers.
        last = None
        for attempt in range(4):
            time.sleep(0.05)
            self.s.reset_input_buffer()
            self.rxbuf = b""
            self.s.write(b"\nH\n")
            time.sleep(0.1)
            self.s.reset_input_buffer()
            try:
                last = self._cmd("R", timeout=0.9)
                if last == "OK":
                    return
            except HwError as e:
                last = str(e)
        raise HwError(f"{self.name} ({self.port}) does not respond - unplug and replug the board ({last})")

    def _configure(self):
        cmds = []
        for it in self.ins:
            k, p = it["kind"], it.get("pin")
            if k == "adc":
                cmds.append((f"CA {p}", it))
            elif k == "di":
                cmds.append((f"CI {p} {it.get('pull', 0)}", it))
            elif k == "touch":
                cmds.append((f"CT {p}", it))
            elif k == "sonar":
                cmds.append((f"CU {p} {it['echo']}", it))
            elif k == "freq":
                cmds.append((f"CF {p} {it.get('edge', 1)} {it.get('pull', 0)}", it))
            elif k == "temp":
                cmds.append(("CC", it))
        for it in self.outs:
            k, p = it["kind"], it["pin"]
            if k == "do":
                cmds.append((f"CO {p}", it))
            elif k == "dac":
                cmds.append((f"CD {p}", it))
            elif k == "pwm":
                cmds.append((f"CP {p} {int(it['freq'])} {int(it['bits'])}", it))
            elif k == "servo":
                cmds.append((f"CS {p} {int(it['min_us'])} {int(it['max_us'])}", it))
            elif k == "rgb":
                cmds.append((f"CN {p}", it))
        for c, it in cmds:
            r = self._cmd(c)
            if r != "OK":
                raise HwError(f"{self.name}: {KIND_NAMES.get(it['kind'])} on GPIO{it.get('pin')}: {r[4:] or r}",
                              it["block"])

    # -------------------------------------------------------------- run
    def start(self):
        if self.mode == "stream":
            if self.dac:
                self._send_dac({}, prefill=True)
                self._send_dac({}, prefill=True)
            r = self._cmd(f"G {self.fs:g} {self.N}")
            if not r.startswith("OK"):
                raise HwError(f"{self.name}: can't start streaming: {r[4:]}")
            try:
                actual = float(r.split()[1])
                if abs(actual - self.fs) / self.fs > 0.002:
                    self.warn("rate", f"{self.name}: the board's sample clock runs at {actual:.2f} Hz "
                                      f"(nearest to {self.fs:g} Hz it can make)")
            except Exception:
                pass

    def warn(self, key, msg):
        if key not in self.warned:
            self.warned.add(key)
            if self.logger:
                self.logger(msg)

    logger = None

    def _parse_inputs(self, vals, hin, n):
        i = 0
        for it in self.ins:
            k, p = it["kind"], it.get("pin")
            if k == "freq":
                hin[(self.name, "freq", p)] = np.full(n, vals[i])
                hin[(self.name, "count", p)] = np.full(n, vals[i + 1])
                i += 2
                continue
            v = vals[i]
            i += 1
            if k == "adc":
                v = v / 1000.0
            hin[(self.name, k, p if k != "temp" else 0)] = np.full(n, v)

    def read(self, hin):
        if self.mode != "stream":
            if not self.ins:
                return
            self.s.write(b"X\n")
            t0 = time.time()
            while True:
                ln = self._readline(max(0.05, 1.5 - (time.time() - t0)))
                if ln is None or time.time() - t0 > 1.5:
                    raise HwError(f"{self.name} ({self.port}) stopped answering - check the USB cable")
                if ln.startswith("Y"):
                    try:
                        vals = [float(x) for x in ln.split()[1:]]
                    except ValueError:
                        continue
                    need = len(self.ins) + sum(1 for it in self.ins if it["kind"] == "freq")
                    if len(vals) != need:
                        continue
                    self._parse_inputs(vals, hin, 1)
                    return
        else:
            self._read_frame(hin)

    def _read_frame(self, hin):
        N = self.N
        t0 = time.time()
        timeout = max(2.0, 4 * N / self.fs)
        while True:
            buf = self.rxbuf
            i = buf.find(b"\xA5\x5A")
            if i >= 0 and len(buf) >= i + 10:
                seq, n, nai, fl, ns, _ = struct.unpack_from("<HHBBBB", buf, i + 2)
                bps = 2 * nai + (4 if fl & 1 else 0)
                L = 10 + n * bps + 4 * ns + 1
                if n != N or nai != len(self.adc) or L > 9000:
                    self.rxbuf = buf[i + 2:]
                    continue
                if len(buf) >= i + L:
                    f = buf[i:i + L]
                    if (sum(f[2:L - 1]) & 0xFF) != f[L - 1]:
                        self.rxbuf = buf[i + 2:]
                        continue
                    self.rxbuf = buf[i + L:]
                    self.frames += 1
                    if self.frames > 3:
                        if fl & 2:
                            self.lost += 1
                        if fl & 2 and self.lost >= 3:
                            self.warn("ovr", f"{self.name}: some samples were lost - the PC or USB link can't keep "
                                             f"up. Lower the rate or close other programs.")
                        if fl & 4:
                            self.warn("dac", f"{self.name}: the DAC ran out of data - analog output paused briefly.")
                    self._decode(f, n, nai, fl, ns, hin)
                    return
            elif i < 0 and len(buf) > 1:
                self.rxbuf = buf[-1:]
            if time.time() - t0 > timeout:
                raise HwError(f"{self.name} ({self.port}) stopped sending data - check the USB cable")
            chunk = self.s.read(max(1, self.s.in_waiting))
            self.rxbuf += chunk

    def _decode(self, f, n, nai, fl, ns, hin):
        bps = 2 * nai + (4 if fl & 1 else 0)
        payload = np.frombuffer(f, dtype=np.uint8, count=n * bps, offset=10).reshape(n, bps)
        for j, it in enumerate(self.adc):
            mv = payload[:, 2 * j].astype(np.uint16) | (payload[:, 2 * j + 1].astype(np.uint16) << 8)
            hin[(self.name, "adc", it["pin"])] = mv.astype(float) / 1000.0
        if fl & 1:
            o = 2 * nai
            m = (payload[:, o].astype(np.uint32) | (payload[:, o + 1].astype(np.uint32) << 8) |
                 (payload[:, o + 2].astype(np.uint32) << 16) | (payload[:, o + 3].astype(np.uint32) << 24))
            for j, it in enumerate(self.di):
                hin[(self.name, "di", it["pin"])] = ((m >> j) & 1).astype(float)
        slow = struct.unpack_from(f"<{ns}f", f, 10 + n * bps) if ns else ()
        i = 0
        for it in self.slow:
            k, p = it["kind"], it.get("pin")
            if k == "freq":
                hin[(self.name, "freq", p)] = np.full(n, slow[i])
                hin[(self.name, "count", p)] = np.full(n, slow[i + 1])
                i += 2
            else:
                hin[(self.name, k, p if k != "temp" else 0)] = np.full(n, slow[i])
                i += 1

    def _send_dac(self, hout, prefill=False):
        N = self.N
        data = np.zeros((N, len(self.dac)), dtype=np.uint8)
        if not prefill:
            for j, it in enumerate(self.dac):
                v = hout.get((self.name, "dac", it["pin"]))
                if v is not None:
                    a = np.asarray(v, dtype=float)
                    if a.size != N:
                        a = np.resize(a, N)
                    data[:, j] = np.clip(np.round(a / VREF * 255.0), 0, 255).astype(np.uint8)
        self.s.write(bytes([0xB5, 0x5B, N & 0xFF, (N >> 8) & 0xFF, len(self.dac)]) + data.tobytes())

    def write(self, hout):
        parts = []
        for it in self.outs:
            k, p = it["kind"], it["pin"]
            v = hout.get((self.name, k, p))
            if k == "rgb":
                r, g, b = v if v is not None else (0, 0, 0)
                parts.append(" ".join(str(int(round(min(max(c, 0.0), 1.0) * 255))) for c in (r, g, b)))
            elif v is None:
                parts.append("-")
            elif k == "do":
                parts.append("1" if v else "0")
            elif k == "dac":
                a = np.asarray(v, dtype=float).reshape(-1)
                parts.append(str(int(np.clip(round(a[-1] / VREF * 255.0), 0, 255))) if self.mode != "stream" else "-")
            elif k == "pwm":
                parts.append(f"{min(max(float(v), 0.0), 1.0):.5f}")
                f = hout.get((self.name, "pwmf", p))
                if f is not None and f > 0 and abs(f - self.pwmf.get(p, it["freq"])) > 1e-6:
                    idx = self.outs.index(it)
                    self.s.write(f"F {idx} {int(round(f))}\n".encode())
                    self.pwmf[p] = f
            elif k == "servo":
                parts.append(f"{min(max(float(v), 0.0), 180.0):.2f}")
        now = time.time()
        if self.mode == "stream" and self.dac:
            self._send_dac(hout)
        msg = None
        if parts and (parts != self.last_w or now - self.last_w_t > 1.0):
            msg = "W " + " ".join(parts) + "\n"
            self.last_w, self.last_w_t = parts, now
        elif (not self.ins or self.mode == "stream") and now - self.last_w_t > 0.5:
            msg = "K\n"
            self.last_w_t = now
        if msg:
            self.s.write(msg.encode())

    def paces(self):
        return self.mode == "stream"

    def close(self):
        try:
            if getattr(self, "s", None) is not None and self.s.is_open:
                try:
                    self.s.write(b"\nH\nR\n")
                    self.s.flush()
                    time.sleep(0.05)
                except Exception:
                    pass
                self.s.close()
        finally:
            with _lock:
                _in_use.discard(self.port)


class Session:
    """All boards used by one run."""

    def __init__(self, req, fs, N, mode, logger=None):
        self.devs = []
        try:
            for name in req.devices():
                items = req.items[name]
                if name == SIM_NAME:
                    self.devs.append(SimBoard(name, items, fs, N, mode))
                    continue
                if not HAVE_SERIAL:
                    raise HwError(f"Board '{name}' needs the pyserial package ({SERIAL_ERROR})")
                b = find_board(name)
                if b is None:
                    scan(force=False)
                    b = find_board(name)
                if b is None:
                    raise HwError(f"Board '{name}' is not connected (or not running the ESP32 Studio firmware). "
                                  f"Click the board chip at the top right to search again.",
                                  items[0]["block"] if items else None)
                d = SerialBoard(name, b, items, fs, N, mode)
                d.logger = logger
                self.devs.append(d)
        except Exception:
            self.close()
            raise

    def start(self):
        for d in self.devs:
            d.start()

    def read(self, hin):
        for d in self.devs:
            d.read(hin)

    def write(self, hout):
        for d in self.devs:
            d.write(hout)

    def hardware_paced(self):
        return any(d.paces() for d in self.devs)

    def close(self):
        for d in self.devs:
            try:
                d.close()
            except Exception:
                pass
        self.devs = []
