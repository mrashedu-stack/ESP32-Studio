# ESP32 Studio serial protocol (firmware v1)

921600 baud 8N1 (or native USB CDC). Text commands end with `\n`; replies end with `\n`.
On boot the board prints `ESP32STUDIO READY`.

| Command | Reply | Meaning |
|---|---|---|
| `?` | `ESP32STUDIO fw=1 model=… rev=… cores=… mac=… name=… dac=0/1 touch=0/1 usb=0/1 core=2/3` | identify |
| `R` | `OK` | stop streaming, return every output to a safe state, forget the configuration |
| `CA pin` | `OK` / `ERR …` | analog input (calibrated mV) |
| `CI pin pull` | | digital input, pull 0 none / 1 up / 2 down |
| `CT pin` | | touch input |
| `CU trig echo` | | HC-SR04 ultrasonic (measured every 60 ms) |
| `CF pin edge pull` | | frequency counter, edge 1 rising / 2 falling |
| `CC` | | chip temperature |
| `CO pin` | | digital output |
| `CD pin` | | DAC output (ESP32: 25/26, S2: 17/18) |
| `CP pin freq bits` | | PWM output (LEDC) |
| `CS pin minUs maxUs` | | servo (50 Hz, 14-bit) |
| `CN pin` | | WS2812 RGB LED |
| `X` | `Y v1 v2 …` | read all inputs in configuration order (ADC mV, DI 0/1, touch raw, sonar cm or -1, freq Hz + count, temp °C) |
| `W v1 v2 …` | – | set all outputs in configuration order (DO 0/1, DAC 0–255, PWM duty 0–1, servo deg, RGB as three 0–255 values); `-` = unchanged |
| `F idx freq` | – | change the frequency of PWM output number idx |
| `K` | – | keep-alive |
| `G rate N` | `OK actualRate` | start streaming: hardware timer at `rate` Hz, frames of N samples |
| `H` | `OK` | stop streaming |
| `N name` | `OK` | store a board name in flash |

If nothing arrives for 3 s while something is configured, the board performs `R` by itself.

## Stream frames (board → PC)

```
A5 5A | seq u16 | N u16 | nAdc u8 | flags u8 | nSlow u8 | 0 |
N × ( nAdc × mV u16 [+ DI bitmask u32 if flags&1] ) | nSlow × float32 | checksum u8
```
flags: bit0 = DI mask present, bit1 = samples lost, bit2 = DAC ran empty. The checksum is the sum of all bytes
after `A5 5A`. Slow values = touch, sonar, freq (Hz, count) and temperature, in configuration order.

## DAC data (PC → board, while streaming)

```
B5 5B | N u16 | nDac u8 | N × nDac bytes (0–255)
```
The data is queued (4096 samples) and played one sample per timer tick. The PC sends two frames ahead.
