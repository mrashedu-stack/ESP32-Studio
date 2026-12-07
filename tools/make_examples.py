"""Generates the example diagrams in ../examples (run: python tools/make_examples.py)."""
import json
import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "examples")
os.makedirs(OUT, exist_ok=True)


class D:
    def __init__(self, name, desc, mode="control", rate=100, frame=0, duration=0):
        self.d = {"version": 1, "name": name, "description": desc,
                  "settings": {"mode": mode, "rate": rate, "frame": frame, "duration": duration},
                  "blocks": [], "wires": []}
        self.n = 0

    def b(self, typ, x, y, label=None, **params):
        self.n += 1
        bid = f"b{self.n}"
        blk = {"id": bid, "type": typ, "x": x, "y": y, "params": params}
        if label:
            blk["label"] = label
        self.d["blocks"].append(blk)
        return bid

    def note(self, x, y, text, w=260, h=110):
        bid = self.b("Note", x, y, text=text)
        self.d["blocks"][-1]["w"] = w
        self.d["blocks"][-1]["h"] = h
        return bid

    def w(self, a, b, ap=0, bp=0):
        self.d["wires"].append({"from": [a, ap], "to": [b, bp]})

    def win(self, bid, x, y, w=460, h=280):
        for blk in self.d["blocks"]:
            if blk["id"] == bid:
                blk["win"] = {"x": x, "y": y, "w": w, "h": h, "closed": False}

    def save(self, fname):
        with open(os.path.join(OUT, fname), "w", encoding="utf-8") as f:
            json.dump(self.d, f, indent=1)


# Pin choices match the simulated board SIM-ESP32 so every example also runs without hardware:
#   DAC25 -> GPIO34, DAC26 -> RC -> GPIO35, PWM23 -> RC -> GPIO32, GPIO16 -> GPIO17, GPIO18 -> GPIO19

# 01 ------------------------------------------------------------------------
e = D("01 Function generator + oscilloscope",
      "The ESP32 as a function generator and oscilloscope: the DAC on GPIO25 makes the waveform and the ADC on GPIO34 "
      "measures it. Put a jumper wire from GPIO25 to GPIO34. Original ESP32 (or S2 with DAC GPIO17).", "stream", 10000)
sl = e.b("Slider", 40, 60, "Frequency (Hz)", min=5, max=300, step=1, value=50)
gen = e.b("SignalGenerator", 260, 60, wave="sine", amplitude=1.2, offset=1.6, frequency=50)
ao = e.b("AnalogOutput", 440, 60, pin=25)
ai = e.b("AnalogInput", 40, 210, pin=34)
sc = e.b("Scope", 470, 190, "Oscilloscope", n=2, span=0.05, trigger="rising", level=1.6, names="generator,GPIO34")
mf = e.b("SignalMeasure", 260, 290, "Frequency", what="frequency", window=0.5)
mr = e.b("SignalMeasure", 260, 370, "RMS", what="rms", window=0.2)
d1 = e.b("Display", 440, 290, "Measured frequency", unit="Hz", decimals=1)
d2 = e.b("Display", 440, 370, "Measured RMS", unit="V")
e.w(sl, gen, 0, 0); e.w(gen, ao); e.w(gen, sc, 0, 0); e.w(ai, sc, 0, 1)
e.w(ai, mf); e.w(ai, mr); e.w(mf, d1); e.w(mr, d2)
e.note(40, 450, "WIRING\njumper GPIO25 -> GPIO34\n\nThe ESP32 DAC is 8-bit (0-3.3 V) - zoom in on the scope to see the steps.\nTry: change the waveform while running.", 330, 110)
e.save("01_function_generator_scope.json")

# 02 ------------------------------------------------------------------------
e = D("02 Blink the on-board LED",
      "The 'hello world' of microcontrollers: blinks the blue LED on GPIO2 of an ESP32 DevKit. "
      "The slider sets the blink rate. No wiring needed.", "control", 100)
sl = e.b("Slider", 40, 60, "Blink rate (Hz)", min=0.2, max=10, step=0.1, value=1)
gen = e.b("SignalGenerator", 260, 60, "Square wave", wave="pulse", amplitude=1, frequency=1, duty=50)
do = e.b("DigitalOutput", 460, 40, "On-board LED", pin=2)
led = e.b("LED", 460, 120, "Screen LED", color="#3b82f6")
e.w(sl, gen, 0, 0); e.w(gen, do); e.w(gen, led)
e.note(40, 200, "No wiring: GPIO2 is the blue LED on most ESP32 DevKits.\n(ESP32-S3/C3 DevKits have an RGB LED instead - see example 15.)\n\nTry: change the Duty cycle of the Square wave.", 360, 110)
e.save("02_blink_led.json")

# 03 ------------------------------------------------------------------------
e = D("03 LED chaser (Knight Rider)",
      "8 LEDs light up one after another and bounce back. Each LED with a 330 ohm resistor from a GPIO pin to GND.",
      "control", 100)
cnt = e.b("Counter", 60, 80, "Position 0..7", rate=8, modulo=8, mode="bounce")
ex = e.b("Expression", 240, 80, "one-hot: 2^n", expr="2**u1", n=1)
po = e.b("DigitalPortOut", 420, 80, pins="16,17,18,19,21,22,23,13")
dp = e.b("Display", 420, 180, "Position", unit="", decimals=0)
e.w(cnt, ex); e.w(ex, po); e.w(cnt, dp)
e.note(40, 260, "WIRING (8 times)\nGPIO16, 17, 18, 19, 21, 22, 23, 13 -> 330 ohm -> LED long leg; LED short leg -> GND\n\nTry: Counter direction 'up', change 'Counts per second' live,\nor change the Expression to 255 - 2**u1.", 470, 120)
e.save("03_led_chaser.json")

# 04 ------------------------------------------------------------------------
e = D("04 Voltmeter and data logger",
      "Measures a potentiometer on GPIO34, smooths it, shows it on a display, bar gauge and scope, "
      "and records it to a CSV file in the logs folder.", "control", 50)
ai = e.b("AnalogInput", 40, 80, pin=34)
ma = e.b("MovingAverage", 220, 80, "Smoothing", n=10)
dsp = e.b("Display", 420, 20, "Voltage", unit="V", decimals=3)
g = e.b("Gauge", 420, 100, "Level", min=0, max=3.3, unit="V")
sc = e.b("Scope", 420, 190, "History", n=1, span=10, names="GPIO34 (V)")
lg = e.b("ToFile", 420, 270, "Recorder", n=1, filename="voltage.csv", every=5)
e.w(ai, ma); e.w(ma, dsp); e.w(ma, g); e.w(ma, sc); e.w(ma, lg)
e.note(40, 200, "WIRING (10k potentiometer)\nouter legs -> 3V3 and GND\nmiddle leg (wiper) -> GPIO34\n\nNever connect more than 3.3 V to an ESP32 pin.\nCSV files go to the 'logs' folder.", 330, 130)
e.save("04_voltmeter_logger.json")

# 05 ------------------------------------------------------------------------
e = D("05 PWM LED dimmer and breathing light",
      "Hardware PWM dims the on-board LED (GPIO2). Use the slider for brightness, or flip the switch for a "
      "'breathing' effect. Brightness looks nicer with a gamma curve (u^2.2).", "control", 50)
sl = e.b("Slider", 40, 40, "Brightness", min=0, max=1, step=0.01, value=0.3)
br = e.b("SignalGenerator", 40, 140, "Breathing", wave="sine", amplitude=0.5, offset=0.5, frequency=0.4)
tg = e.b("Toggle", 40, 240, "Breathe mode")
sw = e.b("Switch", 270, 120, threshold=0.5)
gm = e.b("Expression", 400, 120, "gamma", expr="u1**2.2", n=1)
pwm = e.b("PWMOutput", 560, 110, "LED PWM", pin=2, frequency=1000)
ga = e.b("Gauge", 560, 210, "Duty cycle", min=0, max=1, unit="")
e.w(br, sw, 0, 0); e.w(tg, sw, 0, 1); e.w(sl, sw, 0, 2); e.w(sw, gm); e.w(gm, pwm); e.w(gm, ga)
e.note(270, 320, "No wiring for the on-board LED (GPIO2).\nExternal LED: GPIO -> 330 ohm -> LED -> GND.\nMotor: GPIO -> 1k -> transistor/MOSFET or a motor driver (never directly!).", 400, 100)
e.save("05_pwm_dimmer.json")

# 06 ------------------------------------------------------------------------
e = D("06 Buttons and logic gates",
      "The BOOT button (GPIO0) and an on-screen switch feed AND, OR and XOR gates. The AND result lights the "
      "on-board LED (GPIO2). Add your own button: between a GPIO and GND, Digital Input with pull-up + invert.",
      "control", 50)
btn = e.b("DigitalInput", 40, 50, "BOOT button", pin=0, pull="pull-up", invert=True)
bb = e.b("Toggle", 40, 170, "Screen switch")
g1 = e.b("Logic", 240, 30, "AND", op="AND")
g2 = e.b("Logic", 240, 110, "OR", op="OR")
g3 = e.b("Logic", 240, 190, "XOR", op="XOR")
for i, g in enumerate((g1, g2, g3)):
    e.w(btn, g, 0, 0); e.w(bb, g, 0, 1)
    led = e.b("LED", 400, 30 + 80 * i, ["AND", "OR", "XOR"][i] + " lamp", color=["#22c55e", "#3b82f6", "#f59e0b"][i])
    e.w(g, led)
do = e.b("DigitalOutput", 560, 30, "On-board LED", pin=2)
e.w(g1, do)
lb = e.b("LED", 240, 280, "Button pressed", color="#ef4444")
e.w(btn, lb)
e.note(40, 370, "No wiring needed: press the BOOT button on the DevKit while it runs.\n(Don't press EN/RST - that restarts the board.)", 420, 70)
e.save("06_buttons_logic.json")

# 07 ------------------------------------------------------------------------
e = D("07 Servo control",
      "Moves a hobby servo on GPIO13 with a slider, or sweeps it automatically when the switch is on.", "control", 50)
sl = e.b("Slider", 40, 40, "Angle (deg)", min=0, max=180, step=1, value=90)
sweep = e.b("SignalGenerator", 40, 140, "Sweep", wave="triangle", amplitude=90, offset=90, frequency=0.2)
tg = e.b("Toggle", 40, 240, "Auto sweep")
sw = e.b("Switch", 270, 120, threshold=0.5)
sv = e.b("ServoOutput", 430, 110, pin=13)
ga = e.b("Gauge", 430, 210, "Angle", min=0, max=180, unit="deg")
e.w(sweep, sw, 0, 0); e.w(tg, sw, 0, 1); e.w(sl, sw, 0, 2); e.w(sw, sv); e.w(sw, ga)
e.note(270, 320, "WIRING (SG90 / MG90)\norange/yellow (signal) -> GPIO13\nred -> 5V (VIN)   brown -> GND\nBig servos need their own 5-6 V supply (join the GNDs).", 380, 100)
e.save("07_servo.json")

# 08 ------------------------------------------------------------------------
e = D("08 Touch switch",
      "Capacitive touch: touch a wire, coin or piece of foil on GPIO4 and the on-board LED lights up. "
      "The scope shows the raw sensor value dropping when you touch it.", "control", 50)
t = e.b("TouchInput", 40, 80, pin=4)
do = e.b("DigitalOutput", 280, 40, "On-board LED", pin=2)
led = e.b("LED", 280, 120, "Touched", color="#22c55e")
sc = e.b("Scope", 280, 210, "Touch sensor", n=2, span=10, names="raw,touched x 50")
k = e.b("Gain", 160, 210, "x 50", k=50)
e.w(t, do, 1, 0); e.w(t, led, 1, 0); e.w(t, sc, 0, 0); e.w(t, k, 1, 0); e.w(k, sc, 0, 1)
e.note(40, 320, "WIRING\na wire from GPIO4 to a coin / foil / bare wire end - that's it.\n\nDon't touch it when you press Run (the block learns the untouched value).\nESP32-S2/S3: use GPIO1-14. ESP32-C3 has no touch sensor.", 420, 110)
e.save("08_touch_switch.json")

# 09 ------------------------------------------------------------------------
e = D("09 Ultrasonic parking sensor",
      "An HC-SR04 measures distance. The closer the object, the faster the LED blinks; under 10 cm it stays on.",
      "control", 50)
us = e.b("Ultrasonic", 40, 80, pin=5, echo=14)
dsp = e.b("Display", 260, 20, "Distance", unit="cm", decimals=1)
ga = e.b("Gauge", 260, 100, "Distance", min=0, max=100, unit="cm")
rate = e.b("Expression", 260, 200, "blink rate (Hz)", expr="clip(60/max(u1, 1), 0.5, 12)", n=1)
gen = e.b("SignalGenerator", 450, 200, "Blinker", wave="pulse", amplitude=1, frequency=1, duty=50)
near = e.b("Compare", 450, 290, "closer than 10 cm", op="<", value=10)
orr = e.b("Logic", 620, 240, "OR", op="OR")
do = e.b("DigitalOutput", 760, 220, "Warning LED", pin=2)
led = e.b("LED", 760, 300, "Warning", color="#ef4444")
sc = e.b("Scope", 470, 20, "Distance", n=1, span=20, names="cm")
e.w(us, dsp); e.w(us, ga); e.w(us, rate); e.w(rate, gen, 0, 0); e.w(us, near); e.w(gen, orr, 0, 0); e.w(near, orr, 0, 1)
e.w(orr, do); e.w(orr, led); e.w(us, sc)
e.note(40, 300, "WIRING (HC-SR04)\nVCC -> 5V (VIN), GND -> GND\nTrig -> GPIO5\nEcho -> 1k -> GPIO14, and GPIO14 -> 2k -> GND\n(Echo is a 5 V signal: the divider protects the ESP32)", 360, 120)
e.save("09_ultrasonic_parking.json")

# 10 ------------------------------------------------------------------------
e = D("10 RC circuit step response",
      "A PWM pin through an RC low-pass filter makes an analog voltage (works on every ESP32). A 0/100% duty "
      "square wave gives a step; the measured capacitor voltage is compared with the model 3.3/(RCs+1).",
      "control", 200)
gen = e.b("SignalGenerator", 40, 60, "0/1 square", wave="pulse", amplitude=1, frequency=0.5, duty=50)
pwm = e.b("PWMOutput", 260, 30, pin=23, frequency=20000)
v = e.b("Gain", 260, 120, "duty -> volts", k=3.3)
ai = e.b("AnalogInput", 40, 210, "Capacitor", pin=32)
tf = e.b("TransferFunction", 420, 120, "Model 1/(RCs+1)", num="1", den="0.1 1")
sc = e.b("Scope", 600, 120, "Step response", n=3, span=2, trigger="rising", level=1.6, names="PWM average,measured,model")
e.w(gen, pwm); e.w(gen, v); e.w(v, tf); e.w(v, sc, 0, 0); e.w(ai, sc, 0, 1); e.w(tf, sc, 0, 2)
e.note(40, 320, "WIRING\nGPIO23 -> 10 kOhm -> node X\nnode X -> 10 uF (+) -> GND (-)\nnode X -> GPIO32\n\nTau = RC = 0.1 s: after 0.1 s the capacitor reaches 63%.\nChange 'den' to match your parts: den = RC 1.", 420, 140)
e.save("10_rc_step_response.json")

# 11 ------------------------------------------------------------------------
e = D("11 PID control of an RC circuit",
      "Closed-loop control: the PID sets the PWM duty so the capacitor voltage (GPIO32) follows the setpoint "
      "slider. Same RC circuit as example 10. Tune Kp/Ki/Kd live.", "control", 200)
sp = e.b("Slider", 40, 60, "Setpoint (V)", min=0, max=3, step=0.05, value=1.5)
pid = e.b("PID", 280, 80, kp=0.5, ki=6, kd=0, tf=0.01, umin=0, umax=1)
pwm = e.b("PWMOutput", 480, 80, pin=23, frequency=20000)
ai = e.b("AnalogInput", 40, 200, "Capacitor voltage", pin=32)
sc = e.b("Scope", 500, 200, "Control loop", n=3, span=5, names="setpoint,measured,duty")
d = e.b("Display", 280, 330, "Measured", unit="V")
e.w(sp, pid, 0, 0); e.w(ai, pid, 0, 1); e.w(pid, pwm); e.w(sp, sc, 0, 0); e.w(ai, sc, 0, 1); e.w(pid, sc, 0, 2); e.w(ai, d)
e.note(40, 430, "Same circuit as example 10 (GPIO23 -> 10k -> 10uF to GND, capacitor -> GPIO32).\n\nTry: Ki = 0 (steady-state error), Kp = 3 (fast, PWM saturates), setpoint 3.2 V (can't reach - watch anti-windup).", 460, 100)
e.save("11_pid_rc_circuit.json")

# 12 ------------------------------------------------------------------------
e = D("12 Spectrum analyzer",
      "Generates a 500 Hz square wave on the DAC (GPIO25) and analyzes GPIO34 with an FFT - you can see the odd "
      "harmonics (1.5, 2.5, 3.5 kHz...). Jumper GPIO25 -> GPIO34. Then try a sine or triangle.", "stream", 10000)
gen = e.b("SignalGenerator", 40, 60, wave="square", amplitude=1.2, offset=1.6, frequency=500)
ao = e.b("AnalogOutput", 260, 40, pin=25)
ai = e.b("AnalogInput", 40, 200, pin=34)
spc = e.b("Spectrum", 260, 200, "Spectrum", nfft="4096", scale="dB", fmax=5000, avg=4)
sc = e.b("Scope", 260, 290, "Time signal", n=1, span=0.01, trigger="rising", level=1.6)
e.w(gen, ao); e.w(ai, spc); e.w(ai, sc)
e.note(440, 40, "WIRING\njumper GPIO25 -> GPIO34\n\nOr measure any 0-3.3 V signal on GPIO34\n(e.g. a microphone module's analog output).", 300, 100)
e.save("12_spectrum_analyzer.json")

# 13 ------------------------------------------------------------------------
e = D("13 Digital filtering of a measured signal",
      "The DAC outputs a 3 Hz signal with noise and 50 Hz hum added; the ADC measures it and a 4th-order "
      "Butterworth low-pass recovers the clean signal. Change the cutoff or order live.", "stream", 2000)
s1 = e.b("SignalGenerator", 40, 30, "3 Hz signal", wave="sine", amplitude=0.6, offset=1.6, frequency=3)
s2 = e.b("SignalGenerator", 40, 120, "50 Hz hum", wave="sine", amplitude=0.25, frequency=50)
nz = e.b("Noise", 40, 210, amplitude=0.15)
sm = e.b("Sum", 240, 110, "mix", signs="+++")
ao = e.b("AnalogOutput", 360, 30, pin=25)
ai = e.b("AnalogInput", 360, 180, pin=34)
fl = e.b("Filter", 520, 180, "Low-pass 10 Hz", type="lowpass", order=4, f1=10)
sc = e.b("Scope", 700, 60, "Measured vs filtered", n=2, span=1, names="measured,filtered")
sp = e.b("Spectrum", 700, 200, "Spectrum of measured", nfft="2048", avg=8, fmax=200)
e.w(s1, sm, 0, 0); e.w(s2, sm, 0, 1); e.w(nz, sm, 0, 2); e.w(sm, ao); e.w(ai, fl); e.w(ai, sc, 0, 0); e.w(fl, sc, 0, 1); e.w(ai, sp)
e.note(40, 320, "WIRING\njumper GPIO25 -> GPIO34\n\nTry: filter type 'bandstop' with f1 45, f2 55 Hz to remove only the hum.", 380, 90)
e.save("13_digital_filter.json")

# 14 ------------------------------------------------------------------------
e = D("14 Frequency counter",
      "A PWM signal on GPIO18 (frequency from the slider) is measured by the frequency counter on GPIO19 "
      "(jumper GPIO18 -> GPIO19). Replace the jumper with a hall sensor or encoder to build a tachometer.",
      "control", 50)
sl = e.b("Slider", 40, 60, "Frequency (Hz)", min=1, max=5000, step=1, value=440)
half = e.b("Constant", 40, 160, "50% duty", value=0.5)
pwm = e.b("PWMOutput", 260, 80, pin=18, frequency=440)
fc = e.b("FrequencyCounter", 40, 260, pin=19)
d1 = e.b("Display", 260, 230, "Measured", unit="Hz", decimals=1)
d2 = e.b("Display", 260, 310, "Edges counted", unit="", decimals=0)
sc = e.b("Scope", 460, 200, "Set vs measured", n=2, span=20, names="set,measured")
e.w(half, pwm, 0, 0); e.w(sl, pwm, 0, 1); e.w(fc, d1, 0); e.w(fc, d2, 1); e.w(sl, sc, 0, 0); e.w(fc, sc, 0, 1)
e.note(460, 40, "WIRING\njumper GPIO18 -> GPIO19\n\nWith a piezo buzzer on GPIO18 (and GND) you hear the tone too.", 300, 100)
e.save("14_frequency_counter.json")

# 15 ------------------------------------------------------------------------
e = D("15 RGB LED color mixer and rainbow",
      "Mixes colors on the on-board RGB LED of an ESP32-S3 DevKit (GPIO48) with three sliders, or cycles a rainbow "
      "when the switch is on. Classic ESP32: wire a WS2812 LED to any pin.", "control", 50)
r = e.b("Slider", 40, 30, "Red", min=0, max=1, step=0.01, value=1)
g = e.b("Slider", 40, 110, "Green", min=0, max=1, step=0.01, value=0.2)
b = e.b("Slider", 40, 190, "Blue", min=0, max=1, step=0.01, value=0.6)
tg = e.b("Toggle", 40, 280, "Rainbow")
rr = e.b("Expression", 260, 260, "rainbow R", expr="0.5+0.5*sin(2*pi*0.2*t)", n=1)
rg = e.b("Expression", 260, 330, "rainbow G", expr="0.5+0.5*sin(2*pi*0.2*t + 2.094)", n=1)
rb = e.b("Expression", 260, 400, "rainbow B", expr="0.5+0.5*sin(2*pi*0.2*t + 4.189)", n=1)
sws = [e.b("Switch", 450, 60 + 100 * i, ["R", "G", "B"][i], threshold=0.5) for i in range(3)]
rgb = e.b("RGBLed", 620, 150, pin=48, brightness=0.3)
for i, (sl_, rw) in enumerate(((r, rr), (g, rg), (b, rb))):
    e.w(rw, sws[i], 0, 0); e.w(tg, sws[i], 0, 1); e.w(sl_, sws[i], 0, 2); e.w(sws[i], rgb, 0, i)
e.note(620, 260, "ESP32-S3-DevKitC: GPIO48 (some versions GPIO38)\nESP32-C3/C6-DevKit: GPIO8\nWS2812 strip: DIN -> pin, 5V, GND (first LED only)", 330, 90)
e.save("15_rgb_color_mixer.json")

# 16 ------------------------------------------------------------------------
e = D("16 Automatic night light",
      "A light-dependent resistor (LDR) on GPIO34 measures brightness. When it gets dark the LED turns on; "
      "a relay block with hysteresis stops it from flickering at the threshold.", "control", 20)
ai = e.b("AnalogInput", 40, 60, "Light sensor", pin=34)
ma = e.b("MovingAverage", 220, 60, "Smoothing", n=10)
th = e.b("Slider", 40, 180, "Dark below (V)", min=0, max=3.3, step=0.05, value=1.0)
err = e.b("Sum", 400, 120, "threshold - light", signs="+-")
rel = e.b("Relay", 520, 120, "Hysteresis +/-0.1 V", on_level=0.1, off_level=-0.1, on_value=1, off_value=0)
do = e.b("DigitalOutput", 700, 90, "Lamp (on-board LED)", pin=2)
led = e.b("LED", 700, 170, "Lamp on", color="#facc15")
ga = e.b("Gauge", 400, 20, "Light level", min=0, max=3.3, unit="V")
sc = e.b("Scope", 700, 260, "Light", n=3, span=30, names="light,threshold,lamp")
e.w(ai, ma); e.w(ma, ga); e.w(th, err, 0, 0); e.w(ma, err, 0, 1); e.w(err, rel); e.w(rel, do); e.w(rel, led)
e.w(ma, sc, 0, 0); e.w(th, sc, 0, 1); e.w(rel, sc, 0, 2)
e.note(40, 300, "WIRING\n3V3 -> LDR -> GPIO34 -> 10 kOhm -> GND\n(more light = higher voltage)\n\nCover the LDR with your hand to make it 'night'.", 420, 110)
e.save("16_night_light.json")

# 17 ------------------------------------------------------------------------
e = D("17 Chip thermometer and logger",
      "Reads the ESP32's internal temperature sensor, plots it and logs it to CSV. No wiring - "
      "warm the chip with your finger and watch it rise.", "control", 10)
tc = e.b("ChipTemperature", 40, 80)
dsp = e.b("Display", 260, 30, "Chip temperature", unit="degC", decimals=1)
sc = e.b("Scope", 260, 120, "Temperature", n=1, span=120, names="degC")
lg = e.b("ToFile", 260, 220, "Recorder", n=1, filename="chip_temperature.csv", every=10)
e.w(tc, dsp); e.w(tc, sc); e.w(tc, lg)
e.note(40, 300, "The sensor measures the chip itself (it runs warmer than the room). On the original ESP32 the reading is only approximate.", 380, 80)
e.save("17_chip_thermometer.json")

# 18 ------------------------------------------------------------------------
e = D("18 Simulated plant + PID (no hardware)",
      "Pure software feedback loop: a second-order plant 1/(s^2 + 0.6 s + 1) under PID control with a step setpoint. "
      "Tune the gains live and watch overshoot and settling change.", "control", 200)
st = e.b("SignalGenerator", 40, 60, "Setpoint", wave="square", amplitude=0.5, offset=0.5, frequency=0.05)
pid = e.b("PID", 240, 70, kp=3, ki=1.5, kd=1, tf=0.05, umin=-10, umax=10)
pl = e.b("TransferFunction", 420, 70, "Plant", num="1", den="1 0.6 1")
sc = e.b("Scope", 640, 70, "Response", n=3, span=20, names="setpoint,output,control")
e.w(st, pid, 0, 0); e.w(pid, pl); e.w(pl, pid, 0, 1); e.w(st, sc, 0, 0); e.w(pl, sc, 0, 1); e.w(pid, sc, 0, 2)
e.note(40, 220, "No board needed. The feedback wire from the plant output back into the PID is allowed because the Transfer Function has internal state (it breaks the loop).\n\nTry Kd = 0, or Kp = 10.", 380, 110)
e.save("18_simulated_pid.json")

print("examples written to", os.path.abspath(OUT))
