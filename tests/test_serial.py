import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import mockboard
core = int(os.environ.get("CORE", "3"))
p1, port1, k1 = mockboard.start(core)
p2, port2, k2 = mockboard.start(core, model="ESP32-S3")
os.environ["ESP32STUDIO_EXTRA_PORTS"] = os.pathsep.join([port1, port2])
import hardware
from engine import Engine
os.makedirs('/tmp/es/logs', exist_ok=True)
t0 = time.time(); devs, info = hardware.list_devices(refresh=True); print("scan %.2fs" % (time.time() - t0))
for d in devs: print(" ", d["name"], "|", d["product"])
print("rename ->", hardware.rename_board(port2, "Bench 7!"))
devs, info = hardware.list_devices(refresh=True); print([d["name"] for d in devs])
E = Engine('/tmp/es')
B = lambda i, t, dev=port1, **p: {"id": i, "type": t, "x": 0, "y": 0, "params": dict(device=dev, **p)}
W = lambda a, b, ap=0, bp=0: {"from": [a, ap], "to": [b, bp]}
def run(d, t):
    r = E.start(d); time.sleep(t); s = E.status(); E.stop(); s2 = E.status()
    msgs = [m["text"] for m in s2["msgs"]]; E.msgs.clear(); return r, s, msgs
d = {"settings": {"mode": "control", "rate": 200}, "blocks": [
    B("a", "Constant", value=0.6), B("p", "PWMOutput", pin=23, frequency=5000), B("adc", "AnalogInput", pin=32), B("dsp", "Display"),
    B("v", "Constant", value=2.0), B("dac", "AnalogOutput", pin=25), B("adc2", "AnalogInput", pin=34), B("dsp2", "Display"),
    B("c1", "Constant", value=1), B("do", "DigitalOutput", pin=16), B("di", "DigitalInput", pin=17, pull="none"), B("d2", "Display"),
    B("t", "TouchInput", pin=4), B("u", "Ultrasonic", pin=5, echo=14), B("f", "FrequencyCounter", pin=19), B("p18", "PWMOutput", pin=18, frequency=500),
    B("tmp", "ChipTemperature"), B("d3", "Display"), B("d4", "Display"), B("d5", "Display"), B("d6", "Display"), B("sv", "ServoOutput", pin=13),
    B("s3a", "Constant", dev="Bench7", value=1), B("rgb", "RGBLed", dev="Bench7", pin=21), B("s3adc", "AnalogInput", dev="Bench7", pin=4), B("d7", "Display")],
    "wires": [W("a", "p"), W("adc", "dsp"), W("v", "dac"), W("adc2", "dsp2"), W("c1", "do"), W("di", "d2"), W("u", "d3"), W("f", "d4"), W("tmp", "d5"),
              W("a", "p18"), W("t", "d6"), W("a", "sv"), W("s3a", "rgb"), W("s3adc", "d7")]}
r, s, m = run(d, 1.5); print("CONTROL", r, m); print(" ui", s["ui"]); print(" stats", {k: round(v, 1) if isinstance(v, float) else v for k, v in s["stats"].items()})
# errors on the S3: DAC not available
d2 = {"settings": {"mode": "control", "rate": 50}, "blocks": [B("o", "AnalogOutput", dev="Bench7", pin=25)], "wires": []}
print("S3 DAC:", run(d2, 0.2)[0])
# stream: generator -> DAC25 -> ADC34, scope + freq measure; digital in sampled
d3 = {"settings": {"mode": "stream", "rate": 5000, "frame": 250}, "blocks": [
    B("g", "SignalGenerator", wave="sine", amplitude=1.0, offset=1.5, frequency=50), B("o", "AnalogOutput", pin=25), B("i", "AnalogInput", pin=34),
    B("m", "SignalMeasure", what="frequency", window=0.5), B("dd", "Display"), B("r", "SignalMeasure", what="rms", window=0.2), B("rr", "Display"),
    B("di", "DigitalInput", pin=17, pull="none"), B("dd2", "Display"), B("c", "Constant", value=1), B("do", "DigitalOutput", pin=16),
    B("tmp", "ChipTemperature"), B("dt", "Display")],
    "wires": [W("g", "o"), W("i", "m"), W("m", "dd"), W("i", "r"), W("r", "rr"), W("di", "dd2"), W("c", "do"), W("tmp", "dt")]}
r, s, m = run(d3, 2.5); print("STREAM", r, m); print(" ui", s["ui"]); print(" stats", {k: round(v, 1) if isinstance(v, float) else v for k, v in s["stats"].items()})
# too fast
d4 = {"settings": {"mode": "stream", "rate": 30000}, "blocks": [B("i", "AnalogInput", pin=34), B("i2", "AnalogInput", pin=35)], "wires": []}
print("TOO FAST:", run(d4, 0.2)[0])
# safety timeout: configure and walk away
import serial
s = serial.Serial(port1, 921600, timeout=1); s.write(b"\nR\nCO 16\nW 1\n"); time.sleep(0.2); print("before:", s.read(200)); time.sleep(3.6)
s.write(b"X\n"); print("after timeout X reply (should be just 'Y'):", s.readline()); s.close()
p1.kill(); p2.kill()
