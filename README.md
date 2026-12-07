# ESP32 Studio — visual programming for ESP32

ESP32 Studio is a block-diagram environment, similar to Simulink, for ESP32 boards. You drag blocks onto a canvas,
wire them together, press **▶ Run**, and the diagram runs live on one or more ESP32s connected by USB. It includes
scopes, sliders, switches, LEDs and meters that update while it runs. Students never write code.

How it works: the ESP32 runs a small, fixed **ESP32 Studio firmware** (flashed once). The diagram itself runs on
the PC in a Python engine, and the board does the input/output: ADC, DAC, GPIO, PWM, servo, touch, ultrasonic,
frequency counting and the RGB LED. The editor opens in your web browser (Chrome or Edge). Everything runs
locally; nothing goes to the internet.

It is the sister program of [DAQ Studio](https://github.com/mrashedu-stack/DAQ-Studio) (for NI myDAQ): same editor, same math/control/display blocks, and diagrams
look the same.

**Download:** click the green **Code** button above → **Download ZIP**, unzip it anywhere, and double-click
`start.bat` (Windows). Then flash the firmware onto your ESP32 once (section 2).

---

## 1. One-time setup on the PC (Windows)

1. Unzip the **ESP32Studio** folder anywhere: the Desktop, `Documents` or a USB stick.
2. **Double-click `start.bat`.** On the first start it automatically puts a private, portable Python into
   `ESP32Studio\runtime` and installs numpy, scipy and pyserial into it. It needs no administrator rights,
   doesn't install anything on the system, and needs internet only this once (a few minutes).
   The editor then opens at <http://127.0.0.1:8766>.

   **Moving to another PC (lab benches):** after the first start, copy the *whole* ESP32Studio folder,
   including `runtime`. It works on the other PC immediately, with no internet and no installation.
   If the runtime is ever damaged or missing, `start.bat` rebuilds it by itself.
3. **USB driver**: Windows 10/11 normally installs it automatically from Windows Update the first time a board is
   plugged in. Only if no COM port appears, install the *CP210x* driver
   (<https://www.silabs.com/developers/usb-to-uart-bridge-vcp-drivers>) or the *CH340/CH9102* driver
   (<https://www.wch-ic.com/downloads/CH341SER_EXE.html>), depending on the USB chip on the board.

To quit, close the black console window. **Keep that window open while you work**: it is the program, and the
browser page is only its front end.

DAQ Studio uses port 8765 and ESP32 Studio uses 8766, so both can run at the same time.

## 2. Flash the firmware onto each ESP32 (once per board)

1. Install the **Arduino IDE 2** from <https://www.arduino.cc/en/software>.
2. *File → Preferences → Additional boards manager URLs*: add
   `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
3. *Tools → Board → Boards Manager*: search **esp32** and install **“esp32 by Espressif Systems”**, choosing **version 3.3.13** in the version list (tested on a real ESP32). Versions 2.0.x and 3.x work; the new 4.0 has not been tested yet.
4. Open **`firmware/ESP32Studio/ESP32Studio.ino`**.
5. *Tools → Board*: pick your board:

   | Board | Board menu entry | Notes |
   |---|---|---|
   | ESP32 DevKit / DevKitC / WROOM-32 | **ESP32 Dev Module** | the most common classroom board |
   | ESP32-S3-DevKitC | **ESP32S3 Dev Module** | plug into the port labelled **UART/COM**; keep *USB CDC On Boot: Disabled* |
   | ESP32-S2 / S3 boards with only one USB-C port | ESP32S2/S3 Dev Module | set *USB CDC On Boot: **Enabled*** |
   | ESP32-C3 DevKit / C3 SuperMini | **ESP32C3 Dev Module** | SuperMini: *USB CDC On Boot: **Enabled*** |

   Leave *Core Debug Level* at **None**.
6. *Tools → Port*: pick the board's COM port and click **Upload** (→). If it hangs at “Connecting…”,
   hold the **BOOT** button until the upload starts.
7. Close the Arduino IDE's **Serial Monitor**. While it's open it locks the port.

That's it: the board now shows up in ESP32 Studio. The chip at the top right lists the boards. Click it to search
again or to **rename** a board (e.g. `Bench3`). The name is stored on the board itself, so a diagram that uses
`Bench3` finds it on any PC and any COM port.

**No board handy?** Everything also runs on the built-in simulated board **SIM-ESP32**, so you can build and test
diagrams at home and run them on real hardware unchanged. On a Mac or Linux PC, use `start.sh`. Real boards work
there too, as `/dev/ttyUSB0` or `/dev/cu.usbserial-…`.

---

## 3. Using the editor

| Action | How |
|---|---|
| Add a block | drag it from the left palette, or **double-click the canvas** and type a name |
| Connect | drag from an output port ▸ (right side) to an input port (left side). Drag from the same output again to branch. |
| Settings | click a block; its settings appear on the right. Settings marked **live** can be changed while running. |
| Interact | sliders, switches and push buttons work directly on the block while running |
| Display windows | Scope, XY Graph and Spectrum open floating windows when you run (double-click to reopen); **PNG** saves a picture |
| Pan / zoom | mouse wheel = zoom, middle-drag or **Space**+drag = pan, **F** = fit to window |
| Edit | Del, Ctrl+Z / Ctrl+Y, Ctrl+C / Ctrl+V, Ctrl+D (duplicate), arrow keys nudge |
| Run / stop | **Ctrl+Enter** / **Esc** |
| Save | **Ctrl+S** saves into the `projects` folder; **Open** lists the examples and your projects. ⋯ → *Download* gives a `.json` file to share with students. |

Every hardware block has a **Board** setting. `auto` means “the first ESP32 found.” With several boards connected,
pick one per block; one diagram can use several boards at once.

### Run modes (toolbar)

| Mode | How it runs | Use it for | Rate |
|---|---|---|---|
| **Control** | one step at a time: the PC reads the inputs, runs the diagram and sets the outputs over USB | LEDs, buttons, PWM, servos, sensors, PID/feedback control | 1 – 500 Hz (USB round trip ≈ 1–2 ms) |
| **Stream** | the ESP32 samples its analog and digital inputs on its own hardware timer, and plays DAC samples sent ahead by the PC; the diagram processes a *frame* of samples at a time | oscilloscope, function generator, filters, FFT | up to 10 kHz; ≤ 16 000 samples/s in total (e.g. 1 input at 10 kHz or 2 inputs at 8 kHz) |

In Stream mode, PWM, servo, touch, ultrasonic and other “slow” blocks update once per frame. Output latency is about
two frames.

The status line shows the actual rate and the CPU load. If the message *“some samples were lost”* appears, lower
the rate or the number of analog inputs.

---

## 4. ESP32 hardware blocks

| Block | What it does | Pins (original ESP32 DevKit) |
|---|---|---|
| **Analog Input (ADC)** | voltage in volts, 0 to ≈3.1 V, factory-calibrated | GPIO32–39 best; also 0, 2, 4, 12–15, 25–27 |
| **Analog Output (DAC)** | true analog 0–3.3 V, 8-bit | GPIO25, GPIO26 (ESP32-S2: 17, 18; other chips have no DAC) |
| **Digital Input** | 0/1, internal pull-up/pull-down, invert | any GPIO; GPIO0 = BOOT button |
| **Digital Output** | HIGH/LOW (3.3 V, ≤ 20 mA) | any output GPIO; GPIO2 = blue on-board LED |
| **Digital Port Out / In** | a number as binary on a list of pins | e.g. `16,17,18,19,21,22,23,13` |
| **PWM Output** | hardware PWM, duty 0..1, frequency adjustable live | any output GPIO (up to 8 PWM/servo; S2/S3: 4; C3/C6: 3) |
| **Servo** | hobby servo angle 0–180° | any output GPIO |
| **RGB LED (WS2812)** | color of the on-board NeoPixel | S3-DevKitC: GPIO48 (or 38) · C3/C6: GPIO8 |
| **Touch Input** | capacitive touch: raw value + touched 0/1 | GPIO4, 0, 2, 15, 13, 12, 14, 27, 33, 32 (S2/S3: GPIO1–14) |
| **Ultrasonic (HC-SR04)** | distance in cm (2–400 cm) | trig + echo (echo through a 1k/2k divider: it is 5 V!) |
| **Frequency Counter** | Hz and edge count (interrupt-based, up to ≈50 kHz) | any GPIO |
| **Chip Temperature** | the chip's internal sensor, °C | — |

**Pins to avoid on the original ESP32:** GPIO1 and GPIO3 (the USB serial link), GPIO6–11 (flash memory),
and GPIO34–39 for outputs (input-only). GPIO0, 2, 5, 12 and 15 are *strapping pins*: don't pull them high or
low with external parts while the board powers up.

The app knows each chip's pins. If a block uses a pin the connected chip doesn't have, you get a clear message
before anything happens.

**Electrical limits:** ESP32 pins are **3.3 V and not 5 V tolerant**. Never put more than 3.3 V or a negative
voltage on any pin. Drive motors, relays and big LEDs through a transistor or driver module.

**Safety:** when you press Stop, close the app or pull the cable, every output returns to a safe state within
3 seconds: digital outputs low, PWM off, DAC 0 V.

### Simulated board (SIM-ESP32)

It behaves like an original ESP32 DevKit with these wires:

| Simulated wiring | Used by examples |
|---|---|
| DAC **GPIO25 → GPIO34** (wire). Without the DAC, GPIO34 reads a potentiometer turned slowly back and forth. | 01, 04, 12, 13, 16 |
| DAC **GPIO26 → RC low-pass → GPIO35** (10 kΩ + 10 µF, τ = 100 ms) | |
| PWM **GPIO23 → RC low-pass → GPIO32** (10 kΩ + 10 µF) | 10, 11 |
| jumpers **GPIO16 → GPIO17** and **GPIO18 → GPIO19** | 14 |
| GPIO0 (BOOT) reads 1; touch pads are “touched” for 1 s every 5 s; an HC-SR04 sees a target moving 10–50 cm | 06, 08, 09 |

---

## 5. Examples (Open → Examples)

| # | Example | Hardware |
|---|---|---|
| 01 | Function generator + oscilloscope | jumper GPIO25 → GPIO34 (original ESP32) |
| 02 | Blink the on-board LED | none |
| 03 | LED chaser (Knight Rider) | 8 LEDs + 330 Ω |
| 04 | Voltmeter and data logger (CSV) | potentiometer on GPIO34 |
| 05 | PWM LED dimmer and breathing light | none (on-board LED) |
| 06 | Buttons and logic gates | none (BOOT button) |
| 07 | Servo control | SG90 servo on GPIO13 |
| 08 | Touch switch | a wire or coin on GPIO4 |
| 09 | Ultrasonic parking sensor | HC-SR04 on GPIO5/14 |
| 10 | RC circuit step response vs. model | 10 kΩ + 10 µF: GPIO23 → RC → GPIO32 |
| 11 | PID control of an RC circuit | same RC circuit |
| 12 | Spectrum analyzer (FFT) | jumper GPIO25 → GPIO34 |
| 13 | Digital filtering of a measured signal | jumper GPIO25 → GPIO34 |
| 14 | Frequency counter | jumper GPIO18 → GPIO19 |
| 15 | RGB LED color mixer and rainbow | ESP32-S3 (GPIO48) or C3 (GPIO8) on-board LED |
| 16 | Automatic night light | LDR + 10 kΩ on GPIO34 |
| 17 | Chip thermometer and logger | none |
| 18 | Simulated plant + PID | none (software only) |

Each example has its wiring written in a note on the canvas.

---

## 6. Troubleshooting

| Problem | Fix |
|---|---|
| The board doesn't appear | Was the firmware uploaded? Is the Arduino Serial Monitor closed? Is it a data cable (not charge-only)? Click the board chip → *Search again*. The dialog also lists serial ports that didn't answer. |
| No COM port at all in Windows | install the CP210x or CH340 driver (section 1), or try another cable/USB port |
| “… is open in another program” | close the Arduino IDE Serial Monitor, PuTTY, or another ESP32 Studio window |
| ESP32-S3 not found | either plug into the **UART/COM** USB port, or re-flash with *USB CDC On Boot: Enabled* if you use the native USB port |
| “firmware vX, please re-flash” | the app was updated: upload `ESP32Studio.ino` again |
| “GPIO… has no ADC / is input-only / does not exist” | pick a pin from the table in section 4 (or the Help ? button) |
| “some samples were lost” (Stream) | lower the rate or use fewer analog inputs |
| Analog readings are 0 or stuck at 3.1 V | 0–3.1 V is the measurable range. Check the wiring and use a divider for higher voltages. |
| “Cannot reach the ESP32 Studio server” | the black console window was closed: run `start.bat` again and reload the page |

---

## 7. For instructors: how it is built

```
ESP32Studio/
  start.bat / start.sh        launchers (start.bat runs tools\setup.ps1 on first use)
  tools/setup.ps1             puts a portable Python + packages into runtime/ (Windows)
  runtime/                    created on first start: the private Python (copy it along)
  firmware/ESP32Studio/       Arduino sketch for the boards (+ PROTOCOL.md)
  server/app.py               local web server (http://127.0.0.1:8766)
  server/engine.py            compiles and runs diagrams (control and stream modes)
  server/blocks.py            all blocks - add your own here
  server/hardware.py          board discovery, pin rules per chip, serial driver, simulated board
  web/                        the editor (plain HTML/JS, no build step)
  examples/                   example diagrams (generated by tools/make_examples.py)
  projects/, logs/            your diagrams and CSV recordings
  tests/                      a mock of the ESP32 Arduino API that compiles and runs the firmware on a PC
```

**Adding a block:** write a small class in `server/blocks.py`, as in this example. It appears in the palette
after a restart.

```python
@block
class Square(Block):
    category = "Math & Logic"
    label = "Square"
    inputs = ["u"]
    outputs = ["y"]
    doc = "Outputs u squared."

    def compute(self, ctx, u):
        return [self.inp(u, 0) ** 2]
```

**Supported chips:** ESP32, ESP32-S2, ESP32-S3, ESP32-C3, ESP32-C6, with Arduino-ESP32 core 2.0.x or 3.x.
The serial protocol is documented in `firmware/ESP32Studio/PROTOCOL.md`.

---

## License

MIT License © 2026 Md. Rasheduzzaman, Southeast Missouri State University. See [LICENSE](LICENSE).
