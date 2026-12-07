// Mock ESP32 hardware with the same wiring as ESP32 Studio's simulated board:
//   DAC GPIO25 -> GPIO34 (wire)        DAC GPIO26 -> RC (tau 100 ms) -> GPIO35
//   PWM GPIO23 -> RC (tau 100 ms) -> GPIO32
//   GPIO16 -> GPIO17, GPIO18 -> GPIO19 (jumper wires)
//   HC-SR04 echo: target at 25 cm
#include "Arduino.h"
#include "esp_timer.h"
#include <vector>

MockSerial Serial;
MockESP ESP;

static auto T0 = std::chrono::steady_clock::now();
int64_t esp_timer_get_time() {
  return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - T0).count();
}

static std::mutex gm;
static int mode_[64];
static int level[64];
static double dacV[64];
static std::map<int, std::pair<uint32_t, uint8_t>> pwmCfg;  // pin -> freq,bits
static std::map<int, uint32_t> pwmDuty;                       // pin -> duty counts
static double rc35 = 0, rc32 = 0;
static int64_t rcT = 0;
struct Irq { voidFuncPtrArg fn; void *arg; int mode; };
static std::map<int, Irq> irqs;
static int sonarTrigHigh[64];

static double pwmAvg(int pin) {
  auto it = pwmCfg.find(pin);
  if (it == pwmCfg.end()) return level[pin] ? 3.3 : 0.0;
  return 3.3 * pwmDuty[pin] / double(1u << it->second.second);
}
static void stepRC() {
  int64_t now = esp_timer_get_time();
  double dt = (now - rcT) / 1e6;
  rcT = now;
  double a = std::exp(-dt / 0.1);
  rc35 = a * rc35 + (1 - a) * dacV[26];
  rc32 = a * rc32 + (1 - a) * pwmAvg(23);
}

void pinMode(int pin, int m) { std::lock_guard<std::mutex> l(gm); mode_[pin] = m; if (m == INPUT_PULLUP) level[pin] = 1; }
void digitalWrite(int pin, int v) {
  std::lock_guard<std::mutex> l(gm);
  int was = level[pin];
  level[pin] = v ? 1 : 0;
  // HC-SR04: falling edge on a trigger pin with a sonar echo attached -> echo pulse
  if (was && !v) {
    for (auto &kv : irqs) {
      if (kv.second.mode == CHANGE) {
        int echo = kv.first;
        Irq irq = kv.second;
        std::thread([echo, irq]() {
          std::this_thread::sleep_for(std::chrono::microseconds(300));
          level[echo] = 1; irq.fn(irq.arg);
          std::this_thread::sleep_for(std::chrono::microseconds(1458));  // 25 cm
          level[echo] = 0; irq.fn(irq.arg);
        }).detach();
      }
    }
  }
}
int digitalRead(int pin) {
  std::lock_guard<std::mutex> l(gm);
  int src = pin == 17 ? 16 : pin == 19 ? 18 : -1;
  if (src >= 0 && mode_[src] == OUTPUT) return level[src];
  if (src >= 0 && pwmCfg.count(src)) {
    double f = pwmCfg[src].first, d = pwmDuty[src] / double(1u << pwmCfg[src].second);
    double ph = std::fmod(esp_timer_get_time() * 1e-6 * f, 1.0);
    return ph < d;
  }
  return level[pin];
}
void analogReadResolution(int) {}
uint32_t analogReadMilliVolts(int pin) {
  std::lock_guard<std::mutex> l(gm);
  stepRC();
  double v = 1.0;
  if (pin == 34) v = dacV[25];
  else if (pin == 35) v = rc35;
  else if (pin == 32) v = rc32;
  return (uint32_t)std::lround(std::min(v, 3.1) * 1000);
}
void dacWrite(int pin, uint8_t v) { std::lock_guard<std::mutex> l(gm); stepRC(); dacV[pin] = v * 3.3 / 255.0; }
uint32_t touchRead(int) { return 70; }
float temperatureRead() { return 45.5f; }

static std::thread freqThread;
static std::atomic<bool> freqRun{false};
void attachInterruptArg(int pin, voidFuncPtrArg fn, void *arg, int m) {
  { std::lock_guard<std::mutex> l(gm); irqs[pin] = {fn, arg, m}; }
  if (m != CHANGE && pin == 19 && !freqRun) {  // frequency counter fed by PWM on GPIO18
    freqRun = true;
    std::thread([pin]() {
      while (freqRun) {
        double f = 0;
        Irq irq{};
        { std::lock_guard<std::mutex> l(gm);
          if (pwmCfg.count(18) && pwmDuty[18] > 0) f = pwmCfg[18].first;
          if (irqs.count(pin)) irq = irqs[pin]; }
        if (f <= 0 || !irq.fn) { std::this_thread::sleep_for(std::chrono::milliseconds(5)); continue; }
        irq.fn(irq.arg);
        std::this_thread::sleep_for(std::chrono::microseconds((int64_t)(1e6 / f)));
      }
    }).detach();
  }
}
void detachInterrupt(int pin) { std::lock_guard<std::mutex> l(gm); irqs.erase(pin); if (pin == 19) freqRun = false; }

static void logOut(const char *what, int pin, double v) {
  if (getenv("MOCK_LOG")) fprintf(stderr, "[mock] %s pin=%d v=%g\n", what, pin, v);
}
#if ESP_ARDUINO_VERSION_MAJOR >= 3
bool ledcAttach(int pin, uint32_t f, uint8_t bits) {
  if (f * (double)(1u << bits) > 80e6) return false;
  std::lock_guard<std::mutex> l(gm); pwmCfg[pin] = {f, bits}; pwmDuty[pin] = 0; return true;
}
bool ledcWrite(int pin, uint32_t duty) { std::lock_guard<std::mutex> l(gm); stepRC(); pwmDuty[pin] = duty; logOut("ledcWrite", pin, duty); return true; }
uint32_t ledcChangeFrequency(int pin, uint32_t f, uint8_t bits) { std::lock_guard<std::mutex> l(gm); pwmCfg[pin] = {f, bits}; logOut("freq", pin, f); return f; }
bool ledcDetach(int pin) { std::lock_guard<std::mutex> l(gm); stepRC(); pwmCfg.erase(pin); pwmDuty.erase(pin); return true; }
void rgbLedWrite(int pin, uint8_t r, uint8_t g, uint8_t b) { logOut("rgb", pin, r * 65536 + g * 256 + b); }
#else
static std::map<int, int> chPin;
static std::map<int, std::pair<uint32_t, uint8_t>> chCfg;
uint32_t ledcSetup(uint8_t ch, uint32_t f, uint8_t bits) { chCfg[ch] = {f, bits}; return f; }
void ledcAttachPin(int pin, uint8_t ch) { std::lock_guard<std::mutex> l(gm); chPin[ch] = pin; pwmCfg[pin] = chCfg[ch]; pwmDuty[pin] = 0; }
void ledcWrite(uint8_t ch, uint32_t duty) { std::lock_guard<std::mutex> l(gm); stepRC(); pwmDuty[chPin[ch]] = duty; logOut("ledcWrite", chPin[ch], duty); }
uint32_t ledcChangeFrequency(uint8_t ch, uint32_t f, uint8_t bits) { std::lock_guard<std::mutex> l(gm); pwmCfg[chPin[ch]] = {f, bits}; return f; }
void ledcDetachPin(int pin) { std::lock_guard<std::mutex> l(gm); pwmCfg.erase(pin); pwmDuty.erase(pin); }
void neopixelWrite(int pin, uint8_t r, uint8_t g, uint8_t b) { logOut("rgb", pin, r * 65536 + g * 256 + b); }
#endif

// ---------------- FreeRTOS ----------------
static thread_local MockTask *self = nullptr;
int xTaskCreatePinnedToCore(TaskFunction_t fn, const char *, uint32_t, void *arg, int, TaskHandle_t *h, int) {
  MockTask *t = new MockTask();
  *h = t;
  std::thread([fn, arg, t]() { self = t; fn(arg); }).detach();
  return 1;
}
uint32_t ulTaskNotifyTake(int, uint32_t) {
  std::unique_lock<std::mutex> l(self->m);
  self->cv.wait(l, [] { return self->notes > 0; });
  uint32_t n = self->notes;
  self->notes = 0;
  return n;
}
void xTaskNotifyGive(TaskHandle_t t) {
  { std::lock_guard<std::mutex> l(t->m); t->notes++; }
  t->cv.notify_one();
}

// ---------------- esp_timer ----------------
struct MockTimer { esp_timer_cb_t cb; void *arg; std::atomic<bool> run{false}; std::atomic<int> gen{0}; };
int esp_timer_create(const esp_timer_create_args_t *a, esp_timer_handle_t *h) {
  MockTimer *t = new MockTimer();
  t->cb = a->callback; t->arg = a->arg;
  *h = t;
  return 0;
}
int esp_timer_start_periodic(esp_timer_handle_t t, uint64_t period) {
  t->run = true;
  int g = ++t->gen;
  std::thread([t, period, g]() {
    auto next = std::chrono::steady_clock::now();
    while (t->run && t->gen == g) {
      next += std::chrono::microseconds(period);
      std::this_thread::sleep_until(next);
      t->cb(t->arg);
    }
  }).detach();
  return 0;
}
int esp_timer_stop(esp_timer_handle_t t) { t->run = false; t->gen++; return 0; }

// ---------------- entry ----------------
void setup();
void loop();
int main() {
  setup();
  for (;;) loop();
}
