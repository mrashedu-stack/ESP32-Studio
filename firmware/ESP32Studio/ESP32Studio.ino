/*
  ESP32 Studio firmware
  ---------------------
  Flash this sketch once on every ESP32 board you want to use with ESP32 Studio
  (Arduino IDE: Tools > Board > your ESP32 board, then Upload). After that the board
  is programmed visually from the ESP32 Studio editor over the USB cable.

  Supported chips : ESP32, ESP32-S2, ESP32-S3, ESP32-C3, ESP32-C6
  Arduino core    : esp32 by Espressif, version 2.0.x or 3.x
  Serial          : 921600 baud (USB-UART boards) or native USB CDC

  The board talks a small text + binary protocol with the PC (see PROTOCOL.md).
  If the PC goes quiet for 3 seconds while a diagram is configured, every output
  returns to a safe state (low / 0 V / PWM off).
*/
#include <Arduino.h>
#include <Preferences.h>
#include "esp_timer.h"
#if __has_include("esp_arduino_version.h")
#include "esp_arduino_version.h"
#endif
#ifndef ESP_ARDUINO_VERSION_MAJOR
#define ESP_ARDUINO_VERSION_MAJOR 2
#endif

#define FW_VERSION 1
#define BAUD 921600

#if CONFIG_IDF_TARGET_ESP32 || CONFIG_IDF_TARGET_ESP32S2
#define HAS_DAC 1
#else
#define HAS_DAC 0
#endif
#if CONFIG_IDF_TARGET_ESP32 || CONFIG_IDF_TARGET_ESP32S2 || CONFIG_IDF_TARGET_ESP32S3
#define HAS_TOUCH 1
#else
#define HAS_TOUCH 0
#endif
#if defined(ARDUINO_USB_CDC_ON_BOOT) && ARDUINO_USB_CDC_ON_BOOT
#define NATIVE_USB 1
#else
#define NATIVE_USB 0
#endif

// ----------------------------------------------------------------- items
enum Kind : uint8_t {
  K_NONE = 0,
  // inputs
  K_ADC, K_DI, K_TOUCH, K_SONAR, K_FREQ, K_TEMP,
  // outputs
  K_DO, K_DAC, K_PWM, K_SERVO, K_RGB
};

struct Item {
  uint8_t kind;
  int pin;
  int pin2;          // sonar echo pin
  uint32_t freq;     // pwm frequency
  uint8_t bits;      // pwm resolution
  uint8_t ch;        // ledc channel (core 2.x)
  uint16_t minUs, maxUs;  // servo pulse range
};

struct Sonar {
  int echo;
  volatile int64_t t0;
  volatile int64_t width;
  bool waiting;
  int64_t trigT;
  float cm;
};

struct FreqCtr {
  volatile uint32_t count;
  volatile int64_t lastEdge;
  volatile int64_t period;
  uint32_t winCount;
  int64_t winT;
  float hz;
};

#define MAX_ITEMS 40
static Item ins[MAX_ITEMS], outs[MAX_ITEMS];
static int nIns = 0, nOuts = 0;
static Sonar sonar[MAX_ITEMS];
static FreqCtr fctr[MAX_ITEMS];
static int pwmCount = 0;
static float tempC = 0;
static uint32_t tempT = 0;
static bool haveTemp = false;

// fast (hardware-timed) inputs used by the stream sampler
static int adcPins[MAX_ITEMS], nAdc = 0;
static int diPins[32], nDi = 0;
static int dacPins[2], nDac = 0;

// ----------------------------------------------------------------- serial in
static char line[600];
static int lineLen = 0;
static uint32_t lastRx = 0;

// ----------------------------------------------------------------- stream state
#define NBUF 4
#define BUFSZ 8192
#define HDR 10
static uint8_t fbuf[NBUF][BUFSZ];
static volatile uint16_t fbytes[NBUF];
static volatile bool fready[NBUF];
static volatile int wBuf = 0;
static volatile uint32_t wSamp = 0;
static int rBuf = 0;
static volatile uint8_t sflags = 0;   // bit1: input overrun, bit2: DAC underrun
static uint16_t seq = 0;
static volatile bool streaming = false;
static uint32_t sN = 0, sBps = 0;
static esp_timer_handle_t sTimer = nullptr;
static TaskHandle_t samplerHandle = nullptr;

#define RING 4096                         // DAC samples (per channel) queued from the PC
static uint8_t ring[RING * 2];
static volatile uint32_t rHead = 0, rTail = 0;
static uint8_t dacHold[2] = {0, 0};

// binary packet parser (DAC stream data from PC)
static int binState = 0;    // 0 text, 1 got 0xB5, 2..4 header, 5 payload
static uint8_t binHdr[3];
static uint32_t binLeft = 0, binCol = 0, binNdac = 0;

static Preferences prefs;
static String boardName;

// ================================================================= PWM wrappers
static bool pwmAttach(int pin, uint8_t ch, uint32_t f, uint8_t bits) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  (void)ch;
  return ledcAttach(pin, f, bits);
#else
  if (ledcSetup(ch, f, bits) == 0) return false;
  ledcAttachPin(pin, ch);
  return true;
#endif
}
static void pwmWrite(int pin, uint8_t ch, uint32_t duty) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  (void)ch;
  ledcWrite(pin, duty);
#else
  (void)pin;
  ledcWrite(ch, duty);
#endif
}
static bool pwmFreq(int pin, uint8_t ch, uint32_t f, uint8_t bits) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  (void)ch;
  return ledcChangeFrequency(pin, f, bits) != 0;
#else
  (void)pin;
  return ledcChangeFrequency(ch, f, bits) != 0;
#endif
}
static void pwmDetach(int pin) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcDetach(pin);
#else
  ledcDetachPin(pin);
#endif
}
static void rgbWrite(int pin, uint8_t r, uint8_t g, uint8_t b) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  rgbLedWrite(pin, r, g, b);
#else
  neopixelWrite(pin, r, g, b);
#endif
}

// ================================================================= ISRs
static void IRAM_ATTR sonarIsr(void *arg) {
  Sonar *s = (Sonar *)arg;
  int64_t t = esp_timer_get_time();
  if (digitalRead(s->echo)) {
    s->t0 = t;
  } else if (s->t0) {
    s->width = t - s->t0;
    s->t0 = 0;
  }
}

static void IRAM_ATTR freqIsr(void *arg) {
  FreqCtr *f = (FreqCtr *)arg;
  int64_t t = esp_timer_get_time();
  if (f->lastEdge) f->period = t - f->lastEdge;
  f->lastEdge = t;
  f->count++;
}

// ================================================================= stream sampler
static void doSample() {
  // analog outputs first so they change exactly on the sample clock
#if HAS_DAC
  if (nDac) {
    if (rHead != rTail) {
      uint32_t t = rTail;
      for (int c = 0; c < nDac; c++) {
        dacHold[c] = ring[t * nDac + c];
        dacWrite(dacPins[c], dacHold[c]);
      }
      rTail = (t + 1) % RING;
    } else {
      sflags |= 4;
    }
  }
#endif
  int b = wBuf;
  if (wSamp == 0 && fready[b]) {  // PC is not keeping up: drop this sample
    sflags |= 2;
    return;
  }
  uint8_t *p = fbuf[b] + HDR + wSamp * sBps;
  for (int i = 0; i < nAdc; i++) {
    uint32_t mv = analogReadMilliVolts(adcPins[i]);
    p[0] = mv & 0xFF;
    p[1] = (mv >> 8) & 0xFF;
    p += 2;
  }
  if (nDi) {
    uint32_t m = 0;
    for (int i = 0; i < nDi; i++)
      if (digitalRead(diPins[i])) m |= (1u << i);
    p[0] = m & 0xFF; p[1] = (m >> 8) & 0xFF; p[2] = (m >> 16) & 0xFF; p[3] = (m >> 24) & 0xFF;
  }
  wSamp = wSamp + 1;
  if (wSamp >= sN) {
    fbytes[b] = HDR + sN * sBps;
    fready[b] = true;
    wBuf = (b + 1) % NBUF;
    wSamp = 0;
  }
}

static void samplerTask(void *) {
  for (;;) {
    uint32_t n = ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    if (!streaming) continue;
    // If this task woke up late, several clock ticks are pending: take all of them now
    // (slightly late) instead of dropping them, so the sample count always matches the rate.
    if (n > 32) {  // hopelessly behind: drop the excess and report it
      sflags |= 2;
      n = 32;
    }
    while (n--) doSample();
  }
}

static void timerCb(void *) {
  if (samplerHandle) xTaskNotifyGive(samplerHandle);
}

static void stopStream(bool clearDac = true) {
  if (sTimer) esp_timer_stop(sTimer);
  streaming = false;
  delay(2);
  for (int i = 0; i < NBUF; i++) fready[i] = false;
  wBuf = 0; wSamp = 0; rBuf = 0;
  if (clearDac) rHead = rTail = 0;  // keep DAC data the PC pre-loaded just before 'G'
  sflags = 0;
}

// ================================================================= helpers
static int slowCount() {
  int n = 0;
  for (int i = 0; i < nIns; i++) {
    uint8_t k = ins[i].kind;
    if (k == K_TOUCH || k == K_SONAR || k == K_TEMP) n += 1;
    else if (k == K_FREQ) n += 2;
  }
  return n;
}

static void reply(const char *s) {
  Serial.print(s);
  Serial.print("\n");
}

static void safeReset() {
  stopStream();
  for (int i = 0; i < nOuts; i++) {
    Item &o = outs[i];
    switch (o.kind) {
      case K_DO: digitalWrite(o.pin, LOW); pinMode(o.pin, INPUT); break;
#if HAS_DAC
      case K_DAC: dacWrite(o.pin, 0); break;
#endif
      case K_PWM:
      case K_SERVO: pwmWrite(o.pin, o.ch, 0); pwmDetach(o.pin); pinMode(o.pin, INPUT); break;
      case K_RGB: rgbWrite(o.pin, 0, 0, 0); break;
      default: break;
    }
  }
  for (int i = 0; i < nIns; i++) {
    Item &it = ins[i];
    if (it.kind == K_SONAR) { detachInterrupt(it.pin2); pinMode(it.pin, INPUT); }
    if (it.kind == K_FREQ) detachInterrupt(it.pin);
  }
  nIns = nOuts = 0;
  nAdc = nDi = nDac = 0;
  pwmCount = 0;
  haveTemp = false;
}

static bool pinOk(int pin) {
  return pin >= 0 && pin < SOC_GPIO_PIN_COUNT;
}

static void updateSlow() {
  int64_t now = esp_timer_get_time();
  for (int i = 0; i < nIns; i++) {
    Item &it = ins[i];
    if (it.kind == K_SONAR) {
      Sonar &s = sonar[i];
      if (s.waiting) {
        if (s.width > 0) {
          s.cm = s.width * 0.01715f;
          s.waiting = false;
        } else if (now - s.trigT > 40000) {
          s.cm = -1;
          s.waiting = false;
        }
      }
      if (!s.waiting && now - s.trigT >= 60000) {
        s.width = 0;
        s.t0 = 0;
        digitalWrite(it.pin, HIGH);
        delayMicroseconds(10);
        digitalWrite(it.pin, LOW);
        s.trigT = esp_timer_get_time();
        s.waiting = true;
      }
    } else if (it.kind == K_FREQ) {
      FreqCtr &f = fctr[i];
      if (now - f.winT >= 100000) {
        uint32_t c = f.count;
        uint32_t n = c - f.winCount;
        int64_t per = f.period, last = f.lastEdge;
        if (n >= 20) f.hz = n * 1e6f / (float)(now - f.winT);
        else if (per > 0 && last && (now - last) < 2 * per + 100000) f.hz = 1e6f / (float)per;
        else f.hz = 0;
        f.winCount = c;
        f.winT = now;
      }
    }
  }
  if (haveTemp && millis() - tempT > 500) {
    tempC = temperatureRead();
    tempT = millis();
  }
}

static int slowValues(float *v) {
  int n = 0;
  for (int i = 0; i < nIns; i++) {
    Item &it = ins[i];
    switch (it.kind) {
#if HAS_TOUCH
      case K_TOUCH: v[n++] = (float)touchRead(it.pin); break;
#endif
      case K_SONAR: v[n++] = sonar[i].cm; break;
      case K_FREQ: v[n++] = fctr[i].hz; v[n++] = (float)fctr[i].count; break;
      case K_TEMP: v[n++] = tempC; break;
      default: break;
    }
  }
  return n;
}

static void sendFrames() {
  while (fready[rBuf]) {
    uint8_t *f = fbuf[rBuf];
    uint32_t len = fbytes[rBuf];
    float sv[MAX_ITEMS * 2];
    int ns = slowValues(sv);
    memcpy(f + len, sv, ns * 4);
    len += ns * 4;
    uint8_t fl = sflags;
    sflags = 0;
    f[0] = 0xA5; f[1] = 0x5A;
    f[2] = seq & 0xFF; f[3] = seq >> 8;
    f[4] = sN & 0xFF; f[5] = (sN >> 8) & 0xFF;
    f[6] = (uint8_t)nAdc;
    f[7] = (nDi ? 1 : 0) | fl;
    f[8] = (uint8_t)ns;
    f[9] = 0;
    uint8_t ck = 0;
    for (uint32_t i = 2; i < len; i++) ck += f[i];
    f[len++] = ck;
    Serial.write(f, len);
    seq++;
    fready[rBuf] = false;
    rBuf = (rBuf + 1) % NBUF;
  }
}

static void applyOutputs(char *args) {
  // values for every output in configuration order; DAC is ignored while streaming
  for (int i = 0; i < nOuts; i++) {
    Item &o = outs[i];
    if (o.kind == K_RGB) {
      char *a = strtok(i == 0 ? args : nullptr, " ");
      char *b = strtok(nullptr, " ");
      char *c = strtok(nullptr, " ");
      if (!a || !b || !c) return;
      rgbWrite(o.pin, constrain(atoi(a), 0, 255), constrain(atoi(b), 0, 255), constrain(atoi(c), 0, 255));
      continue;
    }
    char *tok = strtok(i == 0 ? args : nullptr, " ");
    if (!tok) return;
    if (tok[0] == '-' && tok[1] == 0) continue;  // unchanged
    float v = atof(tok);
    switch (o.kind) {
      case K_DO: digitalWrite(o.pin, v > 0.5f ? HIGH : LOW); break;
#if HAS_DAC
      case K_DAC: if (!streaming) dacWrite(o.pin, (uint8_t)constrain((int)(v + 0.5f), 0, 255)); break;
#endif
      case K_PWM: {
        uint32_t full = 1u << o.bits;
        float d = constrain(v, 0.0f, 1.0f);
        pwmWrite(o.pin, o.ch, (uint32_t)(d * full + 0.5f));
        break;
      }
      case K_SERVO: {
        float a = constrain(v, 0.0f, 180.0f);
        float us = o.minUs + (o.maxUs - o.minUs) * a / 180.0f;
        pwmWrite(o.pin, o.ch, (uint32_t)(us * 16384.0f / 20000.0f + 0.5f));
        break;
      }
      default: break;
    }
  }
}

static void sendInputs() {
  char buf[700];
  int n = snprintf(buf, sizeof(buf), "Y");
  for (int i = 0; i < nIns && n < (int)sizeof(buf) - 40; i++) {
    Item &it = ins[i];
    switch (it.kind) {
      case K_ADC: n += snprintf(buf + n, sizeof(buf) - n, " %u", (unsigned)analogReadMilliVolts(it.pin)); break;
      case K_DI: n += snprintf(buf + n, sizeof(buf) - n, " %d", digitalRead(it.pin) ? 1 : 0); break;
#if HAS_TOUCH
      case K_TOUCH: n += snprintf(buf + n, sizeof(buf) - n, " %u", (unsigned)touchRead(it.pin)); break;
#endif
      case K_SONAR: n += snprintf(buf + n, sizeof(buf) - n, " %.1f", sonar[i].cm); break;
      case K_FREQ: n += snprintf(buf + n, sizeof(buf) - n, " %.3f %u", fctr[i].hz, (unsigned)fctr[i].count); break;
      case K_TEMP: n += snprintf(buf + n, sizeof(buf) - n, " %.1f", tempC); break;
      default: n += snprintf(buf + n, sizeof(buf) - n, " 0"); break;
    }
  }
  reply(buf);
}

// ================================================================= commands
static void info() {
  char buf[220];
  uint64_t mac = ESP.getEfuseMac();
  snprintf(buf, sizeof(buf), "ESP32STUDIO fw=%d model=%s rev=%d cores=%d mac=%04X%08X name=%s dac=%d touch=%d usb=%d core=%d",
           FW_VERSION, ESP.getChipModel(), (int)ESP.getChipRevision(), (int)ESP.getChipCores(),
           (unsigned)(uint16_t)(mac >> 32), (unsigned)(uint32_t)mac,
           boardName.length() ? boardName.c_str() : "-", HAS_DAC, HAS_TOUCH, NATIVE_USB, ESP_ARDUINO_VERSION_MAJOR);
  reply(buf);
}

static void configure(char *cmd) {
  // cmd: "CA 34" etc.
  char kind = cmd[1];
  char *tok = strtok(cmd + 2, " ");
  int pin = tok ? atoi(tok) : -1;
  if (kind != 'C' && !pinOk(pin)) { reply("ERR invalid pin"); return; }
  if (streaming) { reply("ERR streaming"); return; }
  if (nIns >= MAX_ITEMS || nOuts >= MAX_ITEMS) { reply("ERR too many blocks"); return; }
  Item it;
  memset(&it, 0, sizeof(it));
  it.pin = pin;
  switch (kind) {
    case 'A':  // analog in
      it.kind = K_ADC;
      pinMode(pin, INPUT);
      analogReadMilliVolts(pin);
      adcPins[nAdc++] = pin;
      ins[nIns++] = it;
      break;
    case 'I': {  // digital in, pull: 0 none, 1 up, 2 down
      char *t = strtok(nullptr, " ");
      int pull = t ? atoi(t) : 0;
      if (nDi >= 32) { reply("ERR too many digital inputs"); return; }
      pinMode(pin, pull == 1 ? INPUT_PULLUP : pull == 2 ? INPUT_PULLDOWN : INPUT);
      it.kind = K_DI;
      diPins[nDi++] = pin;
      ins[nIns++] = it;
      break;
    }
    case 'T':
#if HAS_TOUCH
      it.kind = K_TOUCH;
      touchRead(pin);
      ins[nIns++] = it;
      break;
#else
      reply("ERR this chip has no touch sensor");
      return;
#endif
    case 'U': {  // ultrasonic: trig echo
      char *t = strtok(nullptr, " ");
      int echo = t ? atoi(t) : -1;
      if (!pinOk(echo)) { reply("ERR invalid echo pin"); return; }
      it.kind = K_SONAR;
      it.pin2 = echo;
      pinMode(pin, OUTPUT);
      digitalWrite(pin, LOW);
      pinMode(echo, INPUT);
      Sonar &s = sonar[nIns];
      s.echo = echo; s.t0 = 0; s.width = 0; s.waiting = false; s.trigT = 0; s.cm = -1;
      attachInterruptArg(echo, sonarIsr, &s, CHANGE);
      ins[nIns++] = it;
      break;
    }
    case 'F': {  // frequency counter: pin edge(1 rising, 2 falling)
      char *t = strtok(nullptr, " ");
      int edge = t ? atoi(t) : 1;
      char *pu = strtok(nullptr, " ");
      int pull = pu ? atoi(pu) : 0;
      it.kind = K_FREQ;
      pinMode(pin, pull == 1 ? INPUT_PULLUP : pull == 2 ? INPUT_PULLDOWN : INPUT);
      FreqCtr &f = fctr[nIns];
      f.count = 0; f.lastEdge = 0; f.period = 0; f.winCount = 0; f.winT = esp_timer_get_time(); f.hz = 0;
      attachInterruptArg(pin, freqIsr, &f, edge == 2 ? FALLING : RISING);
      ins[nIns++] = it;
      break;
    }
    case 'C':  // chip temperature
      it.kind = K_TEMP;
      haveTemp = true;
      tempC = temperatureRead();
      tempT = millis();
      ins[nIns++] = it;
      break;
    case 'O':
      it.kind = K_DO;
      pinMode(pin, OUTPUT);
      digitalWrite(pin, LOW);
      outs[nOuts++] = it;
      break;
    case 'D':
#if HAS_DAC
      if (nDac >= 2) { reply("ERR only two DAC channels"); return; }
      it.kind = K_DAC;
      dacWrite(pin, 0);
      dacPins[nDac++] = pin;
      outs[nOuts++] = it;
      break;
#else
      reply("ERR this chip has no DAC (use PWM + RC filter)");
      return;
#endif
    case 'P':    // pwm: pin freq bits
    case 'S': {  // servo: pin minUs maxUs
      char *a = strtok(nullptr, " ");
      char *b = strtok(nullptr, " ");
      if (pwmCount >= 8) { reply("ERR too many PWM/servo outputs"); return; }
      it.ch = (uint8_t)(pwmCount * 2);
      if (kind == 'P') {
        it.kind = K_PWM;
        it.freq = a ? (uint32_t)atol(a) : 1000;
        it.bits = b ? (uint8_t)atoi(b) : 10;
      } else {
        it.kind = K_SERVO;
        it.freq = 50;
        it.bits = 14;
        it.minUs = a ? atoi(a) : 500;
        it.maxUs = b ? atoi(b) : 2500;
      }
      if (!pwmAttach(pin, it.ch, it.freq, it.bits)) { reply("ERR PWM setup failed (frequency/resolution)"); return; }
      pwmWrite(pin, it.ch, 0);
      pwmCount++;
      outs[nOuts++] = it;
      break;
    }
    case 'N':
      it.kind = K_RGB;
      rgbWrite(pin, 0, 0, 0);
      outs[nOuts++] = it;
      break;
    default:
      reply("ERR unknown configure command");
      return;
  }
  reply("OK");
}

static void startStream(char *args) {
  char *a = strtok(args, " ");
  char *b = strtok(nullptr, " ");
  float rate = a ? atof(a) : 0;
  long n = b ? atol(b) : 0;
  if (rate < 1 || rate > 20000 || n < 1) { reply("ERR bad stream settings"); return; }
  sBps = nAdc * 2 + (nDi ? 4 : 0);
  if (HDR + n * sBps + slowCount() * 4 + 1 > BUFSZ) { reply("ERR frame too large - use a smaller frame"); return; }
  stopStream(false);
  sN = n;
  seq = 0;
  uint32_t period = (uint32_t)(1e6f / rate + 0.5f);
  if (period < 50) period = 50;  // esp_timer minimum for periodic timers
  if (!sTimer) {
    esp_timer_create_args_t ta;
    memset(&ta, 0, sizeof(ta));
    ta.callback = timerCb;
    ta.name = "e32s";
    esp_timer_create(&ta, &sTimer);
  }
  char buf[48];
  snprintf(buf, sizeof(buf), "OK %.3f", 1e6f / period);
  reply(buf);
  Serial.flush();
  streaming = true;
  esp_timer_start_periodic(sTimer, period);
}

static void handleLine(char *s) {
  while (*s == ' ') s++;
  if (!*s) return;
  switch (s[0]) {
    case '?': info(); break;
    case 'R': safeReset(); reply("OK"); break;
    case 'C': configure(s); break;
    case 'X': updateSlow(); sendInputs(); break;
    case 'W': applyOutputs(s + 1); break;
    case 'K': break;  // keep-alive
    case 'F': {       // F idx freq : change PWM frequency
      char *a = strtok(s + 1, " ");
      char *b = strtok(nullptr, " ");
      if (!a || !b) break;
      int i = atoi(a);
      if (i >= 0 && i < nOuts && outs[i].kind == K_PWM) {
        uint32_t f = (uint32_t)atol(b);
        if (f > 0 && f != outs[i].freq && pwmFreq(outs[i].pin, outs[i].ch, f, outs[i].bits)) outs[i].freq = f;
      }
      break;
    }
    case 'G': startStream(s + 1); break;
    case 'H': stopStream(); reply("OK"); break;
    case 'N': {  // N name : store a board name
      char *nm = s + 1;
      while (*nm == ' ') nm++;
      String v(nm);
      v.trim();
      if (v.length() > 24) v = v.substring(0, 24);
      prefs.putString("name", v);
      boardName = v;
      reply("OK");
      break;
    }
    default: reply("ERR unknown command"); break;
  }
}

static void rxByte(uint8_t c) {
  switch (binState) {
    case 0:
      if (c == 0xB5) { binState = 1; return; }
      if (c == '\n') {
        line[lineLen] = 0;
        lineLen = 0;
        handleLine(line);
      } else if (c != '\r') {
        if (lineLen < (int)sizeof(line) - 1) line[lineLen++] = (char)c;
      }
      return;
    case 1:
      binState = (c == 0x5B) ? 2 : 0;
      return;
    case 2: case 3: case 4:
      binHdr[binState - 2] = c;
      binState++;
      if (binState == 5) {
        binNdac = binHdr[2];
        binLeft = (uint32_t)(binHdr[0] | (binHdr[1] << 8)) * binNdac;
        binCol = 0;
        if (binLeft == 0 || binNdac == 0 || binNdac > 2) binState = 0;
      }
      return;
    case 5: {
      static uint8_t tmp[2];
      tmp[binCol++] = c;
      if (binCol >= binNdac) {
        binCol = 0;
        uint32_t h = rHead, nh = (h + 1) % RING;
        if (nh != rTail && (int)binNdac == nDac) {
          for (int k = 0; k < nDac; k++) ring[h * nDac + k] = tmp[k];
          rHead = nh;
        }
      }
      if (--binLeft == 0) binState = 0;
      return;
    }
  }
}

// ================================================================= setup / loop
void setup() {
#if !NATIVE_USB
  Serial.setRxBufferSize(8192);
#endif
  Serial.begin(BAUD);
  analogReadResolution(12);
  prefs.begin("e32studio", false);
  boardName = prefs.getString("name", "");
  xTaskCreatePinnedToCore(samplerTask, "e32s_smp", 4096, nullptr, 20, &samplerHandle, 0);
  delay(50);
  reply("");
  reply("ESP32STUDIO READY");
  lastRx = millis();
}

void loop() {
  bool busy = false;
  int budget = 4096;
  while (Serial.available() && budget-- > 0) {
    rxByte((uint8_t)Serial.read());
    lastRx = millis();
    busy = true;
  }
  if (nIns || nOuts || streaming) {
    updateSlow();
    if (streaming && fready[rBuf]) {
      sendFrames();
      busy = true;
    }
    if (millis() - lastRx > 3000) safeReset();  // PC went away: make everything safe
  }
  if (!busy) delay(1);  // let the idle task run (needed on single-core chips)
}
