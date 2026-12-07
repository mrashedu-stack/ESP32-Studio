"""
ESP32 Studio - block library.

Every block is a Python class registered with @block. The class attributes
describe the block to the visual editor (ports, parameters, category, face),
and the methods implement its behaviour.

Signals are numpy float arrays of length ctx.N (one "frame"). In Control mode
N == 1 (one sample per step); in Stream mode N is the frame size.

Unconnected inputs arrive as None. Use self.inp(u, i, default) to get an array.
"""
import math
import os
import time
import csv

import numpy as np

try:
    import warnings
    from scipy import signal as sps
    warnings.filterwarnings("ignore", category=sps.BadCoefficients)
except Exception:  # scipy is optional but strongly recommended
    sps = None

REGISTRY = {}


def block(cls):
    REGISTRY[cls.__name__] = cls
    return cls


def P(name, kind, default, label=None, **kw):
    """Parameter spec. kind: number, int, text, code, choice, bool, device, color."""
    d = dict(name=name, type=kind, default=default, label=label or name)
    d.update(kw)
    return d


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().lower()
    if s in ("inf", "+inf", "infinity"):
        return math.inf
    if s in ("-inf", "-infinity"):
        return -math.inf
    # allow simple expressions like 2*pi or 1/3
    try:
        return float(s)
    except ValueError:
        return float(eval(s, {"__builtins__": {}}, {"pi": math.pi, "e": math.e, "sqrt": math.sqrt}))


def coerce(spec, v):
    k = spec["type"]
    if v is None:
        v = spec["default"]
    try:
        if k == "number":
            return _num(v)
        if k == "int":
            return int(round(_num(v)))
        if k == "bool":
            if isinstance(v, str):
                return v.strip().lower() in ("1", "true", "yes", "on")
            return bool(v)
        return str(v)
    except Exception:
        raise ValueError(f"Parameter '{spec['label']}' has an invalid value: {v!r}")


def parse_vector(s):
    s = str(s).replace(",", " ").replace("[", " ").replace("]", " ").replace(";", " ")
    vals = [_num(x) for x in s.split() if x]
    if not vals:
        raise ValueError("empty coefficient list")
    return np.array(vals, dtype=float)


class BlockError(Exception):
    pass


class Block:
    category = "Misc"
    label = ""
    inputs = []
    outputs = []
    params = []
    nin_param = None      # int parameter that sets the number of inputs (u1..un)
    signs_param = None    # text parameter whose characters set the number of inputs (Sum/Product)
    face = None           # special face drawn on the block in the editor
    window = None         # floating display window: scope / xy / spectrum
    can_break_loop = False
    hardware = False
    tunable_all = True
    doc = ""
    w = 110
    h = None

    def __init__(self, bid, params):
        self.id = bid
        self.p = {}
        for spec in self.params:
            self.p[spec["name"]] = coerce(spec, (params or {}).get(spec["name"], spec["default"]))
        self.breaker = False
        self.ctx = None

    # ---- ports ----
    @classmethod
    def port_names(cls, params):
        ins = list(cls.inputs)
        if cls.nin_param:
            n = max(1, int(round(_num((params or {}).get(cls.nin_param, cls._pdefault(cls.nin_param))))))
            ins = [f"u{i + 1}" for i in range(n)]
        if cls.signs_param:
            s = str((params or {}).get(cls.signs_param, cls._pdefault(cls.signs_param)))
            s = "".join(ch for ch in s if ch in "+-*/") or "+"
            ins = [ch for ch in s]
        return ins, list(cls.outputs)

    @classmethod
    def _pdefault(cls, name):
        for s in cls.params:
            if s["name"] == name:
                return s["default"]
        return None

    @classmethod
    def meta(cls):
        return dict(
            type=cls.__name__, label=cls.label or cls.__name__, category=cls.category,
            inputs=list(cls.inputs), outputs=list(cls.outputs), params=cls.params,
            nin_param=cls.nin_param, signs_param=cls.signs_param, face=cls.face,
            window=cls.window, doc=cls.doc.strip(), hardware=cls.hardware, w=cls.w, h=cls.h,
            tunable=cls.tunable_all, loop=cls.can_break_loop,
        )

    # ---- helpers ----
    def inp(self, u, i, default=0.0):
        if i < len(u) and u[i] is not None:
            return u[i]
        return np.full(self.ctx.N, float(default))

    def connected(self, u, i):
        return i < len(u) and u[i] is not None

    # ---- lifecycle ----
    def hw_requirements(self):
        return []

    def start(self, ctx):
        pass

    def compute(self, ctx, u):
        return []

    def predict(self, ctx):
        raise BlockError("this block cannot break a feedback loop")

    def commit(self, ctx, u):
        pass

    def stop(self):
        pass

    def ui(self):
        return None

    def control(self, value):
        pass

    def tune(self, name, value):
        for spec in self.params:
            if spec["name"] == name:
                self.p[name] = coerce(spec, value)
                self.on_tune(name)
                return True
        return False

    def on_tune(self, name):
        pass


def decimate_minmax(y, max_points=1600):
    """Reduce a long trace for display while keeping peaks (oscilloscope style)."""
    n = len(y)
    if n <= max_points:
        return y, 1.0
    buckets = max_points // 2
    step = n // buckets
    m = y[: buckets * step].reshape(buckets, step)
    out = np.empty(buckets * 2)
    out[0::2] = m.min(axis=1)
    out[1::2] = m.max(axis=1)
    return out, step / 2.0


def r(a, nd=5):
    a = np.asarray(a, dtype=float)
    a = np.where(np.isfinite(a), a, 0.0)
    return np.round(a, nd).tolist()


# =====================================================================
#                              SOURCES
# =====================================================================
@block
class Constant(Block):
    category = "Sources"
    label = "Constant"
    outputs = ["y"]
    params = [P("value", "number", 1.0, "Value")]
    doc = "Outputs a constant value."
    w = 80

    def compute(self, ctx, u):
        return [self.p["value"]]


@block
class Slider(Block):
    category = "Sources"
    label = "Slider"
    outputs = ["y"]
    params = [P("min", "number", 0.0, "Minimum"), P("max", "number", 5.0, "Maximum"),
              P("step", "number", 0.01, "Step"), P("value", "number", 1.0, "Initial value")]
    face = "slider"
    doc = "Interactive slider. Drag it while the diagram is running to change the output live."
    w = 170
    h = 62

    def start(self, ctx):
        self.v = self.p["value"]

    def on_tune(self, name):
        if name == "value":
            self.v = self.p["value"]

    def control(self, value):
        self.v = float(value)

    def compute(self, ctx, u):
        return [self.v]

    def ui(self):
        return {"value": self.v}


@block
class Toggle(Block):
    category = "Sources"
    label = "Toggle Switch"
    outputs = ["y"]
    params = [P("value", "bool", False, "Initially on"), P("on", "number", 1.0, "On value"),
              P("off", "number", 0.0, "Off value")]
    face = "toggle"
    doc = "Interactive on/off switch. Click it while running."
    w = 100
    h = 56

    def start(self, ctx):
        self.state = bool(self.p["value"])

    def control(self, value):
        self.state = bool(value)

    def compute(self, ctx, u):
        return [self.p["on"] if self.state else self.p["off"]]

    def ui(self):
        return {"value": self.state}


@block
class PushButton(Block):
    category = "Sources"
    label = "Push Button"
    outputs = ["y"]
    params = [P("on", "number", 1.0, "Pressed value"), P("off", "number", 0.0, "Released value")]
    face = "button"
    doc = "Momentary button: outputs the pressed value only while you hold it down."
    w = 100
    h = 56

    def start(self, ctx):
        self.state = False

    def control(self, value):
        self.state = bool(value)

    def compute(self, ctx, u):
        return [self.p["on"] if self.state else self.p["off"]]

    def ui(self):
        return {"value": self.state}


def _wave(kind, frac, duty):
    if kind == "sine":
        return np.sin(2 * np.pi * frac)
    if kind == "square":
        return np.where(frac < duty, 1.0, -1.0)
    if kind == "triangle":
        return 1.0 - 4.0 * np.abs(((frac + 0.25) % 1.0) - 0.5)
    if kind == "sawtooth":
        return 2.0 * frac - 1.0
    if kind == "pulse":  # 0..1 unipolar pulse
        return np.where(frac < duty, 1.0, 0.0)
    return np.zeros_like(frac)


@block
class SignalGenerator(Block):
    category = "Sources"
    label = "Signal Generator"
    inputs = ["freq", "amp"]
    outputs = ["y"]
    params = [P("wave", "choice", "sine", "Waveform", options=["sine", "square", "triangle", "sawtooth", "pulse"]),
              P("amplitude", "number", 1.0, "Amplitude"), P("frequency", "number", 10.0, "Frequency (Hz)"),
              P("offset", "number", 0.0, "DC offset"), P("phase", "number", 0.0, "Phase (deg)"),
              P("duty", "number", 50.0, "Duty cycle (%)")]
    doc = """Function generator. Optional inputs override the parameters:
'freq' sets the frequency (Hz) and 'amp' sets the amplitude, so you can drive them from sliders.
'pulse' is a unipolar 0..1 pulse train (amplitude scales it)."""
    w = 140

    def start(self, ctx):
        self.ph = (self.p["phase"] / 360.0) % 1.0

    def compute(self, ctx, u):
        f = self.inp(u, 0, self.p["frequency"]) if self.connected(u, 0) else np.full(ctx.N, self.p["frequency"])
        a = self.inp(u, 1) if self.connected(u, 1) else self.p["amplitude"]
        inc = f * ctx.dt
        ph = self.ph + np.cumsum(inc) - inc
        self.ph = float((ph[-1] + inc[-1]) % 1.0)
        y = self.p["offset"] + a * _wave(self.p["wave"], ph % 1.0, self.p["duty"] / 100.0)
        return [y]


@block
class Step(Block):
    category = "Sources"
    label = "Step"
    outputs = ["y"]
    params = [P("time", "number", 1.0, "Step time (s)"), P("initial", "number", 0.0, "Initial value"),
              P("final", "number", 1.0, "Final value")]
    doc = "Jumps from the initial to the final value at the step time."
    w = 80

    def compute(self, ctx, u):
        return [np.where(ctx.t >= self.p["time"], self.p["final"], self.p["initial"])]


@block
class Ramp(Block):
    category = "Sources"
    label = "Ramp"
    outputs = ["y"]
    params = [P("slope", "number", 1.0, "Slope (/s)"), P("start", "number", 0.0, "Start time (s)"),
              P("initial", "number", 0.0, "Initial output")]
    doc = "Rises linearly with the given slope after the start time."
    w = 80

    def compute(self, ctx, u):
        return [self.p["initial"] + self.p["slope"] * np.maximum(ctx.t - self.p["start"], 0.0)]


@block
class Chirp(Block):
    category = "Sources"
    label = "Chirp (Sweep)"
    outputs = ["y", "f"]
    params = [P("f0", "number", 10.0, "Start frequency (Hz)"), P("f1", "number", 1000.0, "End frequency (Hz)"),
              P("sweep", "number", 5.0, "Sweep time (s)"), P("amplitude", "number", 1.0, "Amplitude"),
              P("log", "bool", True, "Logarithmic sweep")]
    doc = """Frequency sweep that repeats every 'sweep' seconds. Output 'f' is the instantaneous
frequency - plot amplitude vs f on an XY Graph to get a frequency response (Bode-style) plot."""
    w = 140

    def start(self, ctx):
        self.ph = 0.0

    def compute(self, ctx, u):
        T = max(self.p["sweep"], 1e-3)
        x = (ctx.t % T) / T
        f0, f1 = max(self.p["f0"], 1e-3), max(self.p["f1"], 1e-3)
        f = f0 * (f1 / f0) ** x if self.p["log"] else f0 + (f1 - f0) * x
        inc = f * ctx.dt
        ph = self.ph + np.cumsum(inc) - inc
        self.ph = float((ph[-1] + inc[-1]) % 1.0)
        return [self.p["amplitude"] * np.sin(2 * np.pi * ph), f]


@block
class Noise(Block):
    category = "Sources"
    label = "Noise"
    outputs = ["y"]
    params = [P("kind", "choice", "gaussian", "Distribution", options=["gaussian", "uniform"]),
              P("amplitude", "number", 0.1, "Std. dev. / half-range"), P("mean", "number", 0.0, "Mean"),
              P("seed", "int", 0, "Seed (0 = random)")]
    doc = "Random noise source - useful for demonstrating filters and averaging."
    w = 80

    def start(self, ctx):
        self.rng = np.random.default_rng(self.p["seed"] or None)

    def compute(self, ctx, u):
        a = self.p["amplitude"]
        if self.p["kind"] == "uniform":
            y = self.rng.uniform(-a, a, ctx.N)
        else:
            y = self.rng.normal(0, a, ctx.N)
        return [self.p["mean"] + y]


@block
class Clock(Block):
    category = "Sources"
    label = "Clock (time)"
    outputs = ["t"]
    doc = "Outputs the simulation time in seconds."
    w = 80

    def compute(self, ctx, u):
        return [ctx.t]


@block
class Counter(Block):
    category = "Sources"
    label = "Counter"
    outputs = ["n"]
    params = [P("rate", "number", 4.0, "Counts per second"), P("modulo", "int", 8, "Wrap at (modulo)"),
              P("mode", "choice", "up", "Direction", options=["up", "down", "bounce"])]
    doc = "Integer counter: 0,1,2,...,modulo-1 then wraps. 'bounce' goes up and back down (Knight Rider)."
    w = 90

    def compute(self, ctx, u):
        m = max(1, self.p["modulo"])
        c = np.floor(ctx.t * self.p["rate"]).astype(np.int64)
        if self.p["mode"] == "down":
            n = (m - 1) - (c % m)
        elif self.p["mode"] == "bounce" and m > 1:
            period = 2 * (m - 1)
            k = c % period
            n = np.where(k < m, k, period - k)
        else:
            n = c % m
        return [n.astype(float)]


# =====================================================================
#                           ESP32 HARDWARE
# =====================================================================
CAT_HW = "ESP32 Hardware"
DEV = P("device", "device", "auto", "Board")


def PIN(default, label="GPIO pin"):
    return P("pin", "int", default, label)


def _dev(ctx, b):
    return ctx.dev(b.p["device"])


def _pins(text):
    out = []
    for t in str(text).replace(";", ",").replace(" ", ",").split(","):
        t = t.strip().upper().replace("GPIO", "")
        if t:
            out.append(int(t))
    if not out:
        raise BlockError("enter at least one GPIO pin number")
    return out


class HwBlock(Block):
    category = CAT_HW
    hardware = True
    tunable_all = False

    def item(self, kind, **kw):
        d = {"device": self.p["device"], "kind": kind}
        d.update(kw)
        return d


@block
class AnalogInput(HwBlock):
    label = "Analog Input (ADC)"
    outputs = ["V"]
    params = [DEV, PIN(34), P("scale", "number", 1.0, "Multiply by")]
    doc = """Reads a voltage (0 to about 3.1 V) on an ADC pin, in volts (calibrated by the chip).
Never apply more than 3.3 V or a negative voltage. Pins:
ESP32: GPIO32-39 (best), also 0, 2, 4, 12-15, 25-27 · S2/S3: GPIO1-20 · C3: GPIO0-4.
'Multiply by' rescales, e.g. 2 for a 1:2 voltage divider."""
    w = 120

    def hw_requirements(self):
        return [self.item("adc", pin=self.p["pin"])]

    def compute(self, ctx, u):
        return [ctx.hin[(_dev(ctx, self), "adc", self.p["pin"])] * self.p["scale"]]


@block
class AnalogOutput(HwBlock):
    label = "Analog Output (DAC)"
    inputs = ["V"]
    params = [DEV, PIN(25)]
    doc = """True analog output, 0-3.3 V in 256 steps (8-bit DAC).
Only the ESP32 (GPIO25, GPIO26) and ESP32-S2 (GPIO17, GPIO18) have a DAC.
Other chips: use a PWM Output with an RC low-pass filter instead.
Can supply only a few mA - buffer it for loads. Returns to 0 V when the diagram stops."""
    w = 120

    def hw_requirements(self):
        return [self.item("dac", pin=self.p["pin"])]

    def compute(self, ctx, u):
        ctx.hout[(_dev(ctx, self), "dac", self.p["pin"])] = np.clip(self.inp(u, 0), 0.0, 3.3)
        return []


PULLS = ["none", "pull-up", "pull-down"]


@block
class DigitalInput(HwBlock):
    label = "Digital Input"
    outputs = ["bit"]
    params = [DEV, PIN(0), P("pull", "choice", "pull-up", "Internal resistor", options=PULLS),
              P("invert", "bool", False, "Invert (pressed = 1 with pull-up)")]
    doc = """Reads a GPIO pin as 0 or 1 (3.3 V logic - not 5 V tolerant!).
A push button between the pin and GND with 'pull-up' reads 1 when released and 0 when pressed;
tick 'Invert' to get 1 while pressed. GPIO0 is the BOOT button on most DevKits."""
    w = 110

    def hw_requirements(self):
        return [self.item("di", pin=self.p["pin"], pull=PULLS.index(self.p["pull"]))]

    def compute(self, ctx, u):
        v = ctx.hin[(_dev(ctx, self), "di", self.p["pin"])]
        return [1.0 - v if self.p["invert"] else v]


@block
class DigitalOutput(HwBlock):
    label = "Digital Output"
    inputs = ["bit"]
    params = [DEV, PIN(2), P("threshold", "number", 0.5, "On above")]
    doc = """Drives a GPIO pin HIGH (3.3 V) when the input is above the threshold, else LOW.
LEDs need a 220-470 ohm series resistor. Max ~20 mA per pin - use a transistor for motors/relays.
GPIO2 is the blue on-board LED on most ESP32 DevKits."""
    w = 110

    def hw_requirements(self):
        return [self.item("do", pin=self.p["pin"])]

    def compute(self, ctx, u):
        v = self.inp(u, 0)
        ctx.hout[(_dev(ctx, self), "do", self.p["pin"])] = bool(v[-1] > self.p["threshold"])
        return []


@block
class DigitalPortOut(HwBlock):
    label = "Digital Port Out"
    inputs = ["value"]
    params = [DEV, P("pins", "text", "16,17,18,19,21,22,23,13", "GPIO pins (bit 0 first)")]
    doc = """Writes an integer as binary to a list of GPIO pins (first pin = bit 0).
With 8 pins it shows 0-255 - great for LED bar and counter demos."""
    w = 120

    def hw_requirements(self):
        return [self.item("do", pin=p) for p in _pins(self.p["pins"])]

    def compute(self, ctx, u):
        val = int(round(float(self.inp(u, 0)[-1]))) if self.connected(u, 0) else 0
        dev = _dev(ctx, self)
        for i, p in enumerate(_pins(self.p["pins"])):
            ctx.hout[(dev, "do", p)] = bool((val >> i) & 1)
        return []


@block
class DigitalPortIn(HwBlock):
    label = "Digital Port In"
    outputs = ["value"]
    params = [DEV, P("pins", "text", "16,17,18,19", "GPIO pins (bit 0 first)"),
              P("pull", "choice", "pull-up", "Internal resistor", options=PULLS)]
    doc = "Reads several GPIO pins as one binary number (first pin = bit 0) - e.g. DIP switches."
    w = 120

    def hw_requirements(self):
        return [self.item("di", pin=p, pull=PULLS.index(self.p["pull"])) for p in _pins(self.p["pins"])]

    def compute(self, ctx, u):
        dev = _dev(ctx, self)
        v = 0
        for i, p in enumerate(_pins(self.p["pins"])):
            v += int(ctx.hin[(dev, "di", p)][-1] > 0.5) << i
        return [float(v)]


def _pwm_bits(f):
    for bits in range(14, 0, -1):
        if f * (1 << bits) <= 40e6:
            return bits
    return 1


@block
class PWMOutput(HwBlock):
    label = "PWM Output"
    inputs = ["duty", "freq"]
    params = [DEV, PIN(2), P("frequency", "number", 1000.0, "PWM frequency (Hz)")]
    tunable_all = False
    doc = """Hardware PWM (LEDC) on any output pin. Input 'duty' = 0..1 (0 = off, 1 = fully on).
The optional 'freq' input changes the frequency while running (e.g. for a buzzer).
Dim LEDs, set motor speed through a transistor/driver, or add an RC filter
(10 kOhm + 10 uF) to turn it into an analog voltage on chips without a DAC.
Resolution is chosen automatically (14 bits at 1 kHz). Up to 8 PWM/Servo outputs (ESP32), 4 (S2/S3), 3 (C3/C6)."""
    w = 120
    h = 56

    def hw_requirements(self):
        f = max(1.0, self.p["frequency"])
        return [self.item("pwm", pin=self.p["pin"], freq=int(round(f)), bits=_pwm_bits(f))]

    def compute(self, ctx, u):
        dev = _dev(ctx, self)
        d = float(np.clip(self.inp(u, 0, 0.0)[-1], 0.0, 1.0))
        ctx.hout[(dev, "pwm", self.p["pin"])] = d
        if self.connected(u, 1):
            f = float(self.inp(u, 1)[-1])
            if f >= 1:
                ctx.hout[(dev, "pwmf", self.p["pin"])] = f
        return []


@block
class ServoOutput(HwBlock):
    label = "Servo"
    inputs = ["angle"]
    params = [DEV, PIN(13), P("min_us", "number", 500, "Pulse at 0 deg (us)"),
              P("max_us", "number", 2500, "Pulse at 180 deg (us)")]
    doc = """Drives a hobby servo (SG90, MG996R...) on a GPIO pin. Input = angle 0..180 deg.
Wire: servo signal (orange/yellow) -> pin, red -> 5 V (VIN/5V pin or an external supply), brown -> GND.
If the servo buzzes at the ends, narrow the pulse range (e.g. 600-2400 us)."""
    w = 110
    h = 56

    def hw_requirements(self):
        return [self.item("servo", pin=self.p["pin"], min_us=int(self.p["min_us"]), max_us=int(self.p["max_us"]))]

    def compute(self, ctx, u):
        ctx.hout[(_dev(ctx, self), "servo", self.p["pin"])] = float(np.clip(self.inp(u, 0, 90.0)[-1], 0, 180))
        return []


@block
class RGBLed(HwBlock):
    label = "RGB LED (WS2812)"
    inputs = ["R", "G", "B"]
    params = [DEV, PIN(48), P("brightness", "number", 0.3, "Max brightness (0..1)")]
    doc = """Sets the color of a single addressable RGB LED (WS2812 / NeoPixel), inputs 0..1 each.
On-board RGB LED: ESP32-S3-DevKitC GPIO48 (some boards GPIO38), ESP32-C3/C6-DevKit GPIO8.
Classic ESP32 DevKits have no RGB LED - wire a WS2812 (data -> pin, 5V, GND)."""
    w = 120

    def hw_requirements(self):
        return [self.item("rgb", pin=self.p["pin"])]

    def compute(self, ctx, u):
        k = float(np.clip(self.p["brightness"], 0, 1))
        rgb = tuple(float(np.clip(self.inp(u, i)[-1], 0, 1)) * k for i in range(3))
        ctx.hout[(_dev(ctx, self), "rgb", self.p["pin"])] = rgb
        return []


@block
class TouchInput(HwBlock):
    label = "Touch Input"
    outputs = ["raw", "touched"]
    params = [DEV, PIN(4), P("sensitivity", "number", 25.0, "Change for touch (%)")]
    doc = """Capacitive touch sensor - touch a bare wire, foil or coin connected to the pin.
'raw' is the sensor reading; 'touched' is 1 while touched. The block learns the untouched
value during the first 0.5 s, so don't touch the pad when you press Run.
Touch pins - ESP32: GPIO4, 0, 2, 15, 13, 12, 14, 27, 33, 32 · S2/S3: GPIO1-14 · C3/C6: none."""
    w = 120

    def hw_requirements(self):
        return [self.item("touch", pin=self.p["pin"])]

    def start(self, ctx):
        self.base = []
        self.b0 = None

    def compute(self, ctx, u):
        raw = ctx.hin[(_dev(ctx, self), "touch", self.p["pin"])]
        v = float(raw[-1])
        if self.b0 is None:
            self.base.append(v)
            if len(self.base) * ctx.N / ctx.fs >= 0.5 and self.base:
                self.b0 = float(np.median(self.base))
            return [raw, 0.0]
        rel = abs(raw - self.b0) / max(abs(self.b0), 1e-9) * 100.0
        return [raw, (rel > self.p["sensitivity"]).astype(float)]


@block
class Ultrasonic(HwBlock):
    label = "Ultrasonic (HC-SR04)"
    outputs = ["cm", "valid"]
    params = [DEV, P("pin", "int", 5, "Trig pin"), P("echo", "int", 14, "Echo pin")]
    doc = """Distance in cm from an HC-SR04 ultrasonic sensor (2-400 cm, ~16 readings/s).
Wire VCC -> 5V, GND -> GND, Trig -> trig pin, Echo -> echo pin THROUGH A DIVIDER
(1 kOhm + 2 kOhm) because Echo is 5 V. 'valid' is 0 when no echo comes back (the last distance is kept)."""
    w = 140

    def hw_requirements(self):
        return [self.item("sonar", pin=self.p["pin"], echo=self.p["echo"])]

    def start(self, ctx):
        self.last = 0.0

    def compute(self, ctx, u):
        v = ctx.hin[(_dev(ctx, self), "sonar", self.p["pin"])]
        ok = v >= 0
        out = np.where(ok, v, np.nan)
        res = np.empty_like(v)
        last = self.last
        for i in range(len(v)):
            if ok[i]:
                last = out[i]
            res[i] = last
        self.last = last
        return [res, ok.astype(float)]


@block
class FrequencyCounter(HwBlock):
    label = "Frequency Counter"
    outputs = ["Hz", "count"]
    params = [DEV, PIN(19), P("edge", "choice", "rising", "Count edges", options=["rising", "falling"]),
              P("pull", "choice", "none", "Internal resistor", options=PULLS)]
    doc = """Counts edges on a pin with an interrupt: 'Hz' = frequency, 'count' = total edges since Run.
Use it for tachometers, rotary encoders (one channel), hall sensors, flow meters, or to measure a PWM signal.
Up to ~50 kHz; below 10 Hz it measures the period between edges."""
    w = 130

    def hw_requirements(self):
        return [self.item("freq", pin=self.p["pin"], edge=1 if self.p["edge"] == "rising" else 2,
                          pull=PULLS.index(self.p["pull"]))]

    def compute(self, ctx, u):
        dev = _dev(ctx, self)
        return [ctx.hin[(dev, "freq", self.p["pin"])], ctx.hin[(dev, "count", self.p["pin"])]]


@block
class ChipTemperature(HwBlock):
    label = "Chip Temperature"
    outputs = ["degC"]
    params = [DEV]
    doc = """The ESP32's internal temperature sensor in degrees C (updated twice a second).
It measures the chip, not the room - it rises when the chip works hard. On the original ESP32 it is only a rough value."""
    w = 120

    def hw_requirements(self):
        return [self.item("temp", pin=0)]

    def compute(self, ctx, u):
        return [ctx.hin[(_dev(ctx, self), "temp", 0)]]


# =====================================================================
#                           MATH & LOGIC
# =====================================================================
@block
class Gain(Block):
    category = "Math & Logic"
    label = "Gain"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("k", "number", 2.0, "Gain")]
    doc = "y = k * u"
    w = 70

    def compute(self, ctx, u):
        return [self.p["k"] * self.inp(u, 0)]


@block
class Sum(Block):
    category = "Math & Logic"
    label = "Sum"
    outputs = ["y"]
    params = [P("signs", "text", "+-", "Signs (e.g. ++-)")]
    signs_param = "signs"
    doc = "Adds/subtracts its inputs. One input per sign character: '+-' gives u1 - u2."
    w = 60

    def compute(self, ctx, u):
        s = "".join(ch for ch in self.p["signs"] if ch in "+-") or "+"
        y = np.zeros(ctx.N)
        for i, ch in enumerate(s):
            v = self.inp(u, i)
            y = y + v if ch == "+" else y - v
        return [y]


@block
class Product(Block):
    category = "Math & Logic"
    label = "Product"
    outputs = ["y"]
    params = [P("ops", "text", "**", "Operations (e.g. */)")]
    signs_param = "ops"
    doc = "Multiplies (*) or divides (/) its inputs. '*/' gives u1 / u2."
    w = 60

    def compute(self, ctx, u):
        s = "".join(ch for ch in self.p["ops"] if ch in "*/") or "*"
        y = np.ones(ctx.N)
        for i, ch in enumerate(s):
            v = self.inp(u, i, 1.0)
            if ch == "*":
                y = y * v
            else:
                with np.errstate(divide="ignore", invalid="ignore"):
                    y = np.where(v != 0, y / np.where(v == 0, 1, v), np.sign(y) * 1e12)
        return [y]


MATHF = {
    "abs": np.abs, "sqrt": lambda x: np.sqrt(np.abs(x)), "square": np.square, "exp": np.exp,
    "log (ln)": lambda x: np.log(np.maximum(np.abs(x), 1e-300)),
    "log10": lambda x: np.log10(np.maximum(np.abs(x), 1e-300)),
    "sin": np.sin, "cos": np.cos, "tan": np.tan, "sign": np.sign, "floor": np.floor,
    "round": np.round, "reciprocal": lambda x: 1.0 / np.where(x == 0, 1e-12, x),
    "dB (20 log10)": lambda x: 20 * np.log10(np.maximum(np.abs(x), 1e-12)),
}


@block
class MathFunction(Block):
    category = "Math & Logic"
    label = "Math Function"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("func", "choice", "abs", "Function", options=list(MATHF.keys()))]
    doc = "Applies a math function to the input."
    w = 90

    def compute(self, ctx, u):
        return [MATHF[self.p["func"]](self.inp(u, 0))]


@block
class ScaleOffset(Block):
    category = "Math & Logic"
    label = "Scale & Offset"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("k", "number", 100.0, "Scale"), P("b", "number", 0.0, "Offset")]
    doc = "y = k*u + b. Handy for sensor calibration, e.g. LM35: 100 degC per volt."
    w = 90

    def compute(self, ctx, u):
        return [self.p["k"] * self.inp(u, 0) + self.p["b"]]


@block
class MinMax(Block):
    category = "Math & Logic"
    label = "Min / Max"
    outputs = ["y"]
    params = [P("op", "choice", "max", "Operation", options=["max", "min"]), P("n", "int", 2, "Inputs")]
    nin_param = "n"
    doc = "Element-wise minimum or maximum of the inputs."
    w = 70

    def compute(self, ctx, u):
        arrs = [self.inp(u, i) for i in range(max(1, self.p["n"]))]
        return [np.max(arrs, axis=0) if self.p["op"] == "max" else np.min(arrs, axis=0)]


@block
class Saturation(Block):
    category = "Math & Logic"
    label = "Saturation"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("lo", "number", -1.0, "Lower limit"), P("hi", "number", 1.0, "Upper limit")]
    doc = "Clips the signal between the lower and upper limits."
    w = 80

    def compute(self, ctx, u):
        return [np.clip(self.inp(u, 0), self.p["lo"], self.p["hi"])]


SAFE_NS = {k: getattr(np, k) for k in (
    "sin", "cos", "tan", "arcsin", "arccos", "arctan", "arctan2", "sinh", "cosh", "tanh", "exp", "log",
    "log10", "log2", "sqrt", "abs", "sign", "floor", "ceil", "round", "minimum", "maximum", "clip", "where",
    "pi", "e", "mod", "power", "hypot", "degrees", "radians", "heaviside")}
SAFE_NS.update(np=np, min=np.minimum, max=np.maximum)


@block
class Expression(Block):
    category = "Math & Logic"
    label = "Expression"
    outputs = ["y"]
    params = [P("expr", "code", "u1**2 + 0.5*sin(2*pi*t)", "Expression"), P("n", "int", 1, "Inputs")]
    nin_param = "n"
    doc = """Custom formula (numpy syntax). Inputs are u1, u2, ...; time is t.
Functions: sin cos tan exp log log10 sqrt abs sign floor round where clip min max pi ...
Example: where(u1 > 2.5, 1, 0)   or   (u1 - 0.5) * 100"""
    w = 130

    def start(self, ctx):
        try:
            self.code = compile(self.p["expr"], "<expr>", "eval")
        except SyntaxError as e:
            raise BlockError(f"syntax error in expression: {e.msg}")

    def on_tune(self, name):
        if name == "expr":
            try:
                self.code = compile(self.p["expr"], "<expr>", "eval")
            except SyntaxError:
                pass

    def compute(self, ctx, u):
        ns = dict(SAFE_NS)
        ns["t"] = ctx.t
        for i in range(max(1, self.p["n"])):
            ns[f"u{i + 1}"] = self.inp(u, i)
        ns["u"] = ns["u1"]
        try:
            y = eval(self.code, {"__builtins__": {}}, ns)
        except Exception as e:
            raise BlockError(f"expression error: {e}")
        return [np.broadcast_to(np.asarray(y, dtype=float), (ctx.N,)).copy()]


OPS = {">": np.greater, ">=": np.greater_equal, "<": np.less, "<=": np.less_equal,
       "==": lambda a, b: np.isclose(a, b), "!=": lambda a, b: ~np.isclose(a, b)}


@block
class Compare(Block):
    category = "Math & Logic"
    label = "Compare to Constant"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("op", "choice", ">", "Operator", options=list(OPS.keys())),
              P("value", "number", 2.5, "Constant")]
    doc = "Outputs 1 when (u op constant) is true, else 0."
    w = 90

    def compute(self, ctx, u):
        return [OPS[self.p["op"]](self.inp(u, 0), self.p["value"]).astype(float)]


@block
class Relational(Block):
    category = "Math & Logic"
    label = "Relational Operator"
    inputs = ["a", "b"]
    outputs = ["y"]
    params = [P("op", "choice", ">", "Operator", options=list(OPS.keys()))]
    doc = "Outputs 1 when (a op b) is true, else 0."
    w = 100

    def compute(self, ctx, u):
        return [OPS[self.p["op"]](self.inp(u, 0), self.inp(u, 1)).astype(float)]


@block
class Logic(Block):
    category = "Math & Logic"
    label = "Logic Gate"
    outputs = ["y"]
    params = [P("op", "choice", "AND", "Gate", options=["AND", "OR", "XOR", "NAND", "NOR", "XNOR"]),
              P("n", "int", 2, "Inputs")]
    nin_param = "n"
    doc = "Logic gate on inputs (> 0.5 counts as TRUE). Output 0/1."
    w = 80

    def compute(self, ctx, u):
        bits = np.array([self.inp(u, i) > 0.5 for i in range(max(1, self.p["n"]))])
        op = self.p["op"]
        if op in ("AND", "NAND"):
            y = bits.all(axis=0)
        elif op in ("OR", "NOR"):
            y = bits.any(axis=0)
        else:
            y = (bits.sum(axis=0) % 2) == 1
        if op in ("NAND", "NOR", "XNOR"):
            y = ~y
        return [y.astype(float)]


@block
class Not(Block):
    category = "Math & Logic"
    label = "NOT"
    inputs = ["u"]
    outputs = ["y"]
    doc = "Logical NOT: outputs 1 when the input is <= 0.5."
    w = 60

    def compute(self, ctx, u):
        return [(self.inp(u, 0) <= 0.5).astype(float)]


@block
class Switch(Block):
    category = "Math & Logic"
    label = "Switch"
    inputs = ["u1", "ctrl", "u2"]
    outputs = ["y"]
    params = [P("threshold", "number", 0.5, "Pass u1 when ctrl >")]
    doc = "Routes u1 to the output when ctrl > threshold, otherwise u2."
    w = 110

    def compute(self, ctx, u):
        return [np.where(self.inp(u, 1) > self.p["threshold"], self.inp(u, 0), self.inp(u, 2))]


@block
class Relay(Block):
    category = "Math & Logic"
    label = "Relay (Hysteresis)"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("on_level", "number", 3.0, "Switch on above"), P("off_level", "number", 2.0, "Switch off below"),
              P("on_value", "number", 1.0, "Output when on"), P("off_value", "number", 0.0, "Output when off")]
    doc = "Schmitt trigger / thermostat: turns on above one level and off below a lower level."
    w = 90

    def start(self, ctx):
        self.state = False

    def compute(self, ctx, u):
        x = self.inp(u, 0)
        y = np.empty(ctx.N)
        on, off = self.p["on_level"], self.p["off_level"]
        s = self.state
        for i in range(ctx.N):
            if x[i] >= on:
                s = True
            elif x[i] <= off:
                s = False
            y[i] = s
        self.state = s
        return [np.where(y > 0, self.p["on_value"], self.p["off_value"])]


# =====================================================================
#                         DYNAMICS & CONTROL
# =====================================================================
@block
class Integrator(Block):
    category = "Dynamics & Control"
    label = "Integrator"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("k", "number", 1.0, "Gain"), P("x0", "number", 0.0, "Initial value"),
              P("lower", "number", "-inf", "Lower limit"), P("upper", "number", "inf", "Upper limit")]
    can_break_loop = True
    doc = "y = x0 + k * integral(u dt), optionally limited. Can be used inside feedback loops."
    w = 70

    def start(self, ctx):
        self.x = self.p["x0"]

    def _limited(self):
        return math.isfinite(self.p["lower"]) or math.isfinite(self.p["upper"])

    def compute(self, ctx, u):
        v = self.inp(u, 0) * self.p["k"] * ctx.dt
        if not self._limited():
            y = self.x + np.cumsum(v) - v
            self.x = float(y[-1] + v[-1])
            return [y]
        y = np.empty(ctx.N)
        x, lo, hi = self.x, self.p["lower"], self.p["upper"]
        for i in range(ctx.N):
            y[i] = x
            x = min(max(x + v[i], lo), hi)
        self.x = x
        return [y]

    def predict(self, ctx):
        return [np.full(ctx.N, self.x)]

    def commit(self, ctx, u):
        v = self.inp(u, 0) * self.p["k"] * ctx.dt
        self.x = float(min(max(self.x + float(np.sum(v)), self.p["lower"]), self.p["upper"]))


@block
class Derivative(Block):
    category = "Dynamics & Control"
    label = "Derivative"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("tau", "number", 0.0, "Smoothing time constant (s)")]
    doc = "Rate of change du/dt (backward difference), optionally smoothed by a first-order filter."
    w = 70

    def start(self, ctx):
        self.prev = None
        self.yf = 0.0

    def compute(self, ctx, u):
        x = self.inp(u, 0)
        prev = x[0] if self.prev is None else self.prev
        d = np.diff(np.concatenate([[prev], x])) / ctx.dt
        self.prev = float(x[-1])
        tau = self.p["tau"]
        if tau > 0:
            a = ctx.dt / (tau + ctx.dt)
            y = np.empty(ctx.N)
            yf = self.yf
            for i in range(ctx.N):
                yf += a * (d[i] - yf)
                y[i] = yf
            self.yf = yf
            return [y]
        return [d]


@block
class TransferFunction(Block):
    category = "Dynamics & Control"
    label = "Transfer Function"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("num", "text", "1", "Numerator (s)"), P("den", "text", "0.1 1", "Denominator (s)")]
    can_break_loop = True
    tunable_all = False
    doc = """Continuous transfer function N(s)/D(s), coefficients in descending powers of s.
Example: num = 1, den = 0.1 1  ->  1 / (0.1 s + 1)  (first-order lag, tau = 0.1 s).
Discretized with zero-order hold at the run sample rate. Great for simulating a plant."""
    w = 120

    def start(self, ctx):
        if sps is None:
            raise BlockError("Transfer Function needs scipy (pip install scipy)")
        num, den = parse_vector(self.p["num"]), parse_vector(self.p["den"])
        if abs(den[0]) < 1e-15:
            raise BlockError("leading denominator coefficient must be non-zero")
        if len(num) > len(den):
            raise BlockError("transfer function must be proper (numerator order <= denominator order)")
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            numd, dend, _ = sps.cont2discrete((num, den), ctx.dt, method="zoh")
        self.b = np.atleast_1d(np.squeeze(numd)).astype(float)
        self.a = np.atleast_1d(np.squeeze(dend)).astype(float)
        if self.breaker:
            A, B, C, D = sps.tf2ss(self.b, self.a)
            if np.max(np.abs(D)) > 1e-9:
                raise BlockError("in a feedback loop the transfer function must be strictly proper (num order < den order)")
            self.A, self.B, self.C = A, B[:, 0], C[0]
            self.xs = np.zeros(A.shape[0])
        else:
            self.zi = np.zeros(max(len(self.a), len(self.b)) - 1)

    def compute(self, ctx, u):
        y, self.zi = sps.lfilter(self.b, self.a, self.inp(u, 0), zi=self.zi)
        return [y]

    def predict(self, ctx):
        return [np.full(ctx.N, float(self.C @ self.xs))]

    def commit(self, ctx, u):
        for v in self.inp(u, 0):
            self.xs = self.A @ self.xs + self.B * v


@block
class UnitDelay(Block):
    category = "Dynamics & Control"
    label = "Unit Delay"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("initial", "number", 0.0, "Initial output")]
    can_break_loop = True
    doc = "Delays the signal by one sample (z^-1). Use it to break feedback loops in Control mode."
    w = 70

    def start(self, ctx):
        self.prev = self.p["initial"]
        self.last = np.full(ctx.N, self.p["initial"])

    def compute(self, ctx, u):
        x = self.inp(u, 0)
        y = np.concatenate([[self.prev], x[:-1]])
        self.prev = float(x[-1])
        return [y]

    def predict(self, ctx):
        return [self.last.copy()]

    def commit(self, ctx, u):
        self.last = self.inp(u, 0).copy()


@block
class PID(Block):
    category = "Dynamics & Control"
    label = "PID Controller"
    inputs = ["setpoint", "measured"]
    outputs = ["u"]
    params = [P("kp", "number", 1.0, "Kp"), P("ki", "number", 0.0, "Ki"), P("kd", "number", 0.0, "Kd"),
              P("tf", "number", 0.01, "Derivative filter (s)"),
              P("umin", "number", -10.0, "Output min"), P("umax", "number", 10.0, "Output max")]
    doc = """PID controller with output limits, anti-windup and filtered derivative (on measurement).
Error = setpoint - measured. If 'measured' is unconnected, 'setpoint' is used as the error.
All gains can be tuned live while running."""
    w = 150

    def start(self, ctx):
        self.I = 0.0
        self.yprev = None
        self.D = 0.0

    def compute(self, ctx, u):
        r = self.inp(u, 0)
        meas_conn = self.connected(u, 1)
        y = self.inp(u, 1) if meas_conn else np.zeros(ctx.N)
        e = r - y if meas_conn else r
        pv = y if meas_conn else -r  # derivative acts on measurement
        kp, ki, kd, tf = self.p["kp"], self.p["ki"], self.p["kd"], max(self.p["tf"], 0.0)
        lo, hi, dt = self.p["umin"], self.p["umax"], ctx.dt
        out = np.empty(ctx.N)
        I, D = self.I, self.D
        yp = pv[0] if self.yprev is None else self.yprev
        a = dt / (tf + dt) if tf > 0 else 1.0
        for i in range(ctx.N):
            draw = -(pv[i] - yp) / dt
            yp = pv[i]
            D += a * (draw - D)
            v = kp * e[i] + I + kd * D
            uo = min(max(v, lo), hi)
            # conditional integration (anti-windup)
            if not ((uo >= hi and e[i] > 0) or (uo <= lo and e[i] < 0)):
                I += ki * e[i] * dt
            out[i] = uo
        self.I, self.D, self.yprev = I, D, yp
        return [out]


@block
class MovingAverage(Block):
    category = "Signal Processing"
    label = "Moving Average"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("n", "int", 10, "Window (samples)")]
    doc = "Average of the last n samples - a simple low-pass/noise filter."
    w = 100

    def start(self, ctx):
        self.hist = np.zeros(0)

    def compute(self, ctx, u):
        n = max(1, self.p["n"])
        x = np.concatenate([self.hist, self.inp(u, 0)])
        c = np.cumsum(np.concatenate([[0.0], x]))
        L = len(x)
        idx = np.arange(L - ctx.N, L)
        lo = np.maximum(idx - n + 1, 0)
        y = (c[idx + 1] - c[lo]) / (idx - lo + 1)
        self.hist = x[-(n - 1):] if n > 1 else np.zeros(0)
        return [y]


@block
class Filter(Block):
    category = "Signal Processing"
    label = "Filter (Butterworth)"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("type", "choice", "lowpass", "Type", options=["lowpass", "highpass", "bandpass", "bandstop"]),
              P("order", "int", 4, "Order"), P("f1", "number", 50.0, "Cutoff / low edge (Hz)"),
              P("f2", "number", 200.0, "High edge (Hz, band types)")]
    doc = "Digital Butterworth filter. Cutoff frequencies must be below half the sample rate."
    w = 110

    def start(self, ctx):
        self._design(ctx)

    def _design(self, ctx):
        if sps is None:
            raise BlockError("Filter needs scipy (pip install scipy)")
        ny = ctx.fs / 2.0
        t = self.p["type"]
        wn = [self.p["f1"], self.p["f2"]] if t in ("bandpass", "bandstop") else self.p["f1"]
        if np.any(np.asarray(wn) >= ny) or np.any(np.asarray(wn) <= 0):
            raise BlockError(f"cutoff must be between 0 and {ny:g} Hz (half the sample rate)")
        self.sos = sps.butter(max(1, min(10, self.p["order"])), wn, btype=t, fs=ctx.fs, output="sos")
        self.zi = np.zeros((self.sos.shape[0], 2))

    def on_tune(self, name):
        try:
            self._design(self.ctx)
        except BlockError:
            pass

    def compute(self, ctx, u):
        y, self.zi = sps.sosfilt(self.sos, self.inp(u, 0), zi=self.zi)
        return [y]


@block
class SignalMeasure(Block):
    category = "Signal Processing"
    label = "Measure"
    inputs = ["u"]
    outputs = ["y"]
    params = [P("what", "choice", "rms", "Measurement",
                options=["mean", "rms", "ac rms", "peak-to-peak", "max", "min", "frequency"]),
              P("window", "number", 0.5, "Window (s)")]
    doc = """Measures the signal over a sliding window: mean (DC), RMS, AC RMS, peak-to-peak,
max, min or frequency (zero crossings). Like the measurement buttons on an oscilloscope."""
    w = 100

    def start(self, ctx):
        self.buf = np.zeros(0)
        self.val = 0.0

    def compute(self, ctx, u):
        L = max(2, int(self.p["window"] * ctx.fs))
        self.buf = np.concatenate([self.buf, self.inp(u, 0)])[-L:]
        b = self.buf
        w = self.p["what"]
        if w == "mean":
            v = b.mean()
        elif w == "rms":
            v = math.sqrt(float(np.mean(b * b)))
        elif w == "ac rms":
            v = float(np.std(b))
        elif w == "peak-to-peak":
            v = float(b.max() - b.min())
        elif w == "max":
            v = float(b.max())
        elif w == "min":
            v = float(b.min())
        else:
            m = b.mean()
            hyst = 0.1 * float(np.std(b)) + 1e-9
            s = np.where(b > m + hyst, 1, np.where(b < m - hyst, -1, 0))
            s = s[s != 0]
            rising = np.flatnonzero((s[1:] == 1) & (s[:-1] == -1))
            if len(rising) >= 2:
                # crossing positions in the original buffer, then cycles / elapsed time
                pos = np.flatnonzero(np.where(b > m + hyst, 1, np.where(b < m - hyst, -1, 0)) != 0)[rising + 1]
                v = (len(rising) - 1) * ctx.fs / max(1, pos[-1] - pos[0])
            else:
                v = 0.0
        self.val = float(v)
        return [self.val]


# =====================================================================
#                        DISPLAYS & LOGGING
# =====================================================================
COLORS = ["#2563eb", "#dc2626", "#16a34a", "#d97706"]


@block
class Scope(Block):
    category = "Displays & Logging"
    label = "Scope"
    params = [P("n", "int", 2, "Inputs (1-4)"), P("span", "number", 1.0, "Time span (s)"),
              P("autoscale", "bool", True, "Autoscale Y"), P("ymin", "number", -10.0, "Y min"),
              P("ymax", "number", 10.0, "Y max"),
              P("trigger", "choice", "off (roll)", "Trigger", options=["off (roll)", "rising", "falling"]),
              P("level", "number", 0.0, "Trigger level (ch 1)"),
              P("names", "text", "", "Channel names (comma sep.)")]
    nin_param = "n"
    window = "scope"
    doc = """Oscilloscope with up to 4 channels. Double-click to open its window.
Trigger 'rising'/'falling' on channel 1 gives a stable display of periodic signals."""
    w = 80

    def start(self, ctx):
        self.nch = max(1, min(4, self.p["n"]))
        self.buf = np.zeros((self.nch, 0))
        self.tend = 0.0

    def compute(self, ctx, u):
        L = int(min(self.p["span"] * ctx.fs, 400000))
        keep = 2 * L if self.p["trigger"] != "off (roll)" else L
        new = np.vstack([self.inp(u, i) for i in range(self.nch)])
        self.buf = np.concatenate([self.buf, new], axis=1)[:, -max(keep, 2):]
        self.tend = float(ctx.t[-1])
        self.fs = ctx.fs
        return []

    def ui(self):
        L = max(2, int(min(self.p["span"] * self.fs, 400000)))
        b = self.buf
        trig = None
        if self.p["trigger"] != "off (roll)" and b.shape[1] >= L + 2:
            x = b[0]
            lv = self.p["level"]
            if self.p["trigger"] == "rising":
                idx = np.flatnonzero((x[:-1] < lv) & (x[1:] >= lv))
            else:
                idx = np.flatnonzero((x[:-1] > lv) & (x[1:] <= lv))
            idx = idx[idx + L <= b.shape[1]]
            if len(idx):
                trig = int(idx[-1])
        if trig is not None:
            win = b[:, trig:trig + L]
            t0 = 0.0
        else:
            win = b[:, -L:]
            t0 = self.tend - (win.shape[1] - 1) / self.fs
        ys, step = [], 1.0
        for ch in win:
            d, step = decimate_minmax(ch)
            ys.append(r(d))
        names = [s.strip() for s in self.p["names"].split(",")] if self.p["names"].strip() else []
        names = [(names[i] if i < len(names) and names[i] else f"ch{i + 1}") for i in range(self.nch)]
        return {"t0": t0, "dt": step / self.fs, "y": ys, "span": self.p["span"], "triggered": trig is not None,
                "names": names, "auto": self.p["autoscale"], "ymin": self.p["ymin"], "ymax": self.p["ymax"],
                "trigmode": self.p["trigger"]}


@block
class XYGraph(Block):
    category = "Displays & Logging"
    label = "XY Graph"
    inputs = ["x", "y"]
    params = [P("span", "number", 1.0, "History (s)"), P("autoscale", "bool", True, "Autoscale"),
              P("xmin", "number", -10.0, "X min"), P("xmax", "number", 10.0, "X max"),
              P("ymin", "number", -10.0, "Y min"), P("ymax", "number", 10.0, "Y max"),
              P("xlabel", "text", "x", "X label"), P("ylabel", "text", "y", "Y label"),
              P("lines", "bool", False, "Connect points")]
    window = "xy"
    doc = "Plots y against x (e.g. I-V curves, Lissajous figures, frequency response)."
    w = 90

    def start(self, ctx):
        self.bx = np.zeros(0)
        self.by = np.zeros(0)

    def compute(self, ctx, u):
        L = int(min(self.p["span"] * ctx.fs, 400000))
        self.bx = np.concatenate([self.bx, self.inp(u, 0)])[-L:]
        self.by = np.concatenate([self.by, self.inp(u, 1)])[-L:]
        return []

    def ui(self):
        n = len(self.bx)
        step = max(1, n // 2500)
        return {"x": r(self.bx[::step]), "y": r(self.by[::step]), "auto": self.p["autoscale"],
                "xmin": self.p["xmin"], "xmax": self.p["xmax"], "ymin": self.p["ymin"], "ymax": self.p["ymax"],
                "xlabel": self.p["xlabel"], "ylabel": self.p["ylabel"], "lines": self.p["lines"]}


@block
class Spectrum(Block):
    category = "Displays & Logging"
    label = "Spectrum Analyzer"
    inputs = ["u"]
    params = [P("nfft", "choice", "4096", "FFT size", options=["256", "512", "1024", "2048", "4096", "8192", "16384"]),
              P("scale", "choice", "dB", "Scale", options=["dB", "linear"]),
              P("fmax", "number", 0.0, "Max frequency shown (0 = Nyquist)"),
              P("avg", "int", 4, "Averages")]
    window = "spectrum"
    doc = "FFT spectrum (Hann window) of the input. Shows the strongest frequency."
    w = 90

    def start(self, ctx):
        self.buf = np.zeros(0)
        self.acc = None
        self.fs = ctx.fs

    def compute(self, ctx, u):
        n = int(self.p["nfft"])
        self.buf = np.concatenate([self.buf, self.inp(u, 0)])[-n:]
        return []

    def ui(self):
        n = len(self.buf)
        if n < 16:
            return None
        x = self.buf - self.buf.mean()
        w = np.hanning(n)
        mag = np.abs(np.fft.rfft(x * w)) * 2 / w.sum()
        f = np.fft.rfftfreq(n, 1 / self.fs)
        if self.acc is None or len(self.acc) != len(mag):
            self.acc = mag
        else:
            a = 1.0 / max(1, self.p["avg"])
            self.acc = (1 - a) * self.acc + a * mag
        m = self.acc
        fmax = self.p["fmax"] if self.p["fmax"] > 0 else self.fs / 2
        sel = f <= fmax
        f, m = f[sel], m[sel]
        pk = int(np.argmax(m[1:]) + 1) if len(m) > 2 else 0
        step = max(1, len(m) // 1200)
        if step > 1:
            k = len(m) // step
            m2 = m[:k * step].reshape(k, step).max(axis=1)
            f2 = f[:k * step].reshape(k, step)[:, 0]
        else:
            m2, f2 = m, f
        y = 20 * np.log10(np.maximum(m2, 1e-7)) if self.p["scale"] == "dB" else m2
        return {"f": r(f2, 2), "y": r(y, 4), "scale": self.p["scale"],
                "peak_f": float(f[pk]) if len(f) else 0.0, "peak_a": float(m[pk]) if len(m) else 0.0}


@block
class Display(Block):
    category = "Displays & Logging"
    label = "Numeric Display"
    inputs = ["u"]
    params = [P("decimals", "int", 3, "Decimals"), P("unit", "text", "V", "Unit"),
              P("mode", "choice", "last", "Show", options=["last", "frame mean"])]
    face = "display"
    doc = "Shows the value of a signal right on the block."
    w = 130
    h = 54

    def start(self, ctx):
        self.v = 0.0

    def compute(self, ctx, u):
        x = self.inp(u, 0)
        self.v = float(x.mean() if self.p["mode"] == "frame mean" else x[-1])
        return []

    def ui(self):
        return {"value": self.v}


@block
class Gauge(Block):
    category = "Displays & Logging"
    label = "Bar Gauge"
    inputs = ["u"]
    params = [P("min", "number", 0.0, "Min"), P("max", "number", 5.0, "Max"), P("unit", "text", "V", "Unit")]
    face = "gauge"
    doc = "Horizontal bar meter showing the signal between min and max."
    w = 150
    h = 54

    def start(self, ctx):
        self.v = 0.0

    def compute(self, ctx, u):
        self.v = float(self.inp(u, 0)[-1])
        return []

    def ui(self):
        return {"value": self.v}


@block
class LED(Block):
    category = "Displays & Logging"
    label = "LED Indicator"
    inputs = ["u"]
    params = [P("threshold", "number", 0.5, "On above"), P("color", "color", "#22c55e", "Color")]
    face = "led"
    doc = "On-screen lamp that lights when the input exceeds the threshold."
    w = 70
    h = 56

    def start(self, ctx):
        self.v = False

    def compute(self, ctx, u):
        self.v = bool(self.inp(u, 0)[-1] > self.p["threshold"])
        return []

    def ui(self):
        return {"value": self.v}


@block
class ToFile(Block):
    category = "Displays & Logging"
    label = "Log to CSV"
    params = [P("n", "int", 2, "Inputs"), P("filename", "text", "data.csv", "File name"),
              P("every", "int", 1, "Keep every n-th sample"),
              P("timestamp", "bool", True, "Add date/time to file name")]
    nin_param = "n"
    tunable_all = False
    doc = "Records the inputs with a time column to a CSV file in the DAQStudio 'logs' folder (opens in Excel)."
    w = 90

    def start(self, ctx):
        os.makedirs(ctx.logdir, exist_ok=True)
        name = os.path.basename(self.p["filename"]) or "data.csv"
        if not name.lower().endswith(".csv"):
            name += ".csv"
        if self.p["timestamp"]:
            stem, ext = os.path.splitext(name)
            name = f"{stem}_{time.strftime('%Y%m%d_%H%M%S')}{ext}"
        self.path = os.path.join(ctx.logdir, name)
        self.f = open(self.path, "w", newline="")
        self.w_ = csv.writer(self.f)
        self.n = max(1, self.p["n"])
        self.w_.writerow(["t"] + [f"u{i + 1}" for i in range(self.n)])
        self.rows = 0
        self.k = 0
        self.last_flush = time.time()
        ctx.log(f"Logging to {self.path}")

    def compute(self, ctx, u):
        every = max(1, self.p["every"])
        cols = [ctx.t] + [self.inp(u, i) for i in range(self.n)]
        data = np.vstack(cols).T
        idx = np.arange(self.k, self.k + ctx.N)
        sel = (idx % every) == 0
        self.k += ctx.N
        rows = data[sel]
        if len(rows):
            self.w_.writerows(np.round(rows, 7).tolist())
            self.rows += len(rows)
        if time.time() - self.last_flush > 1.0:
            self.f.flush()
            self.last_flush = time.time()
        return []

    def stop(self):
        try:
            self.f.close()
        except Exception:
            pass

    def ui(self):
        return {"rows": self.rows, "file": os.path.basename(self.path)}


@block
class Note(Block):
    category = "Annotation"
    label = "Text Note"
    params = [P("text", "code", "Double-click to edit this note.", "Text")]
    face = "note"
    doc = "A text note on the diagram (wiring instructions, explanations). It does nothing when running."
    w = 220
    h = 80


def library():
    cats = ["Sources", "ESP32 Hardware", "Math & Logic", "Dynamics & Control", "Signal Processing",
            "Displays & Logging", "Annotation"]
    return {"categories": cats, "blocks": {k: v.meta() for k, v in REGISTRY.items()}}
