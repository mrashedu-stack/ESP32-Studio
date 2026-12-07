// Minimal host-side mock of the ESP32 Arduino API, for testing the ESP32 Studio
// firmware on Linux. The serial port is a pseudo-terminal (fd from env MOCK_FD).
#pragma once
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <string>
#include <thread>
#include <mutex>
#include <condition_variable>
#include <atomic>
#include <chrono>
#include <functional>
#include <map>
#include <unistd.h>
#include <fcntl.h>
#include <poll.h>

#define IRAM_ATTR
#define CONFIG_IDF_TARGET_ESP32 1
#define SOC_GPIO_PIN_COUNT 40
#define INPUT 0x01
#define OUTPUT 0x03
#define INPUT_PULLUP 0x05
#define INPUT_PULLDOWN 0x09
#define HIGH 1
#define LOW 0
#define RISING 1
#define FALLING 2
#define CHANGE 3
#define pdTRUE 1
#define portMAX_DELAY 0xffffffffu
#ifndef constrain
#define constrain(amt, low, high) ((amt) < (low) ? (low) : ((amt) > (high) ? (high) : (amt)))
#endif

int64_t esp_timer_get_time();
inline uint32_t millis() { return (uint32_t)(esp_timer_get_time() / 1000); }
inline uint32_t micros() { return (uint32_t)esp_timer_get_time(); }
inline void delay(uint32_t ms) { std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }
inline void delayMicroseconds(uint32_t us) { std::this_thread::sleep_for(std::chrono::microseconds(us)); }

class String {
 public:
  std::string s;
  String() {}
  String(const char *c) : s(c ? c : "") {}
  String(const std::string &x) : s(x) {}
  unsigned length() const { return (unsigned)s.size(); }
  const char *c_str() const { return s.c_str(); }
  void trim() {
    size_t a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
    s = (a == std::string::npos) ? "" : s.substr(a, b - a + 1);
  }
  String substring(unsigned a, unsigned b) const { return String(s.substr(a, b - a)); }
};

class MockSerial {
 public:
  int fd = -1;
  uint8_t buf[65536];
  int head = 0, tail = 0;
  void begin(unsigned long) {
    const char *e = getenv("MOCK_FD");
    fd = e ? atoi(e) : 1;
  }
  void setRxBufferSize(size_t) {}
  void fill() {
    if (fd < 0) return;
    uint8_t tmp[4096];
    struct pollfd p = {fd, POLLIN, 0};
    while (poll(&p, 1, 0) > 0 && (p.revents & POLLIN)) {
      ssize_t n = ::read(fd, tmp, sizeof(tmp));
      if (n <= 0) { if (n == 0) exit(0); break; }
      for (ssize_t i = 0; i < n; i++) { buf[head] = tmp[i]; head = (head + 1) % sizeof(buf); }
    }
    if (p.revents & (POLLHUP | POLLERR)) {}
  }
  int available() { fill(); int n = (head - tail + sizeof(buf)) % sizeof(buf); if (!n && getenv("MOCK_YIELD")) usleep(200); return n; }
  int read() { if (head == tail) return -1; int c = buf[tail]; tail = (tail + 1) % sizeof(buf); return c; }
  size_t write(const uint8_t *b, size_t n) {
    size_t off = 0;
    while (off < n) { ssize_t k = ::write(fd, b + off, n - off); if (k <= 0) { usleep(200); continue; } off += k; }
    return n;
  }
  size_t print(const char *s) { return write((const uint8_t *)s, strlen(s)); }
  void flush() {}
};
extern MockSerial Serial;

// ---------------- GPIO / analog ----------------
void pinMode(int pin, int mode);
void digitalWrite(int pin, int v);
int digitalRead(int pin);
void analogReadResolution(int);
uint32_t analogReadMilliVolts(int pin);
void dacWrite(int pin, uint8_t v);
uint32_t touchRead(int pin);
float temperatureRead();
typedef void (*voidFuncPtrArg)(void *);
void attachInterruptArg(int pin, voidFuncPtrArg fn, void *arg, int mode);
void detachInterrupt(int pin);

#if ESP_ARDUINO_VERSION_MAJOR >= 3
bool ledcAttach(int pin, uint32_t f, uint8_t bits);
bool ledcWrite(int pin, uint32_t duty);
uint32_t ledcChangeFrequency(int pin, uint32_t f, uint8_t bits);
bool ledcDetach(int pin);
void rgbLedWrite(int pin, uint8_t r, uint8_t g, uint8_t b);
#else
uint32_t ledcSetup(uint8_t ch, uint32_t f, uint8_t bits);
void ledcAttachPin(int pin, uint8_t ch);
void ledcWrite(uint8_t ch, uint32_t duty);
uint32_t ledcChangeFrequency(uint8_t ch, uint32_t f, uint8_t bits);
void ledcDetachPin(int pin);
void neopixelWrite(int pin, uint8_t r, uint8_t g, uint8_t b);
#endif

class MockESP {
 public:
  uint64_t getEfuseMac() { return 0x1122334455AAull; }
  const char *getChipModel() { return getenv("MOCK_MODEL") ? getenv("MOCK_MODEL") : "ESP32-D0WD-V3"; }
  int getChipRevision() { return 3; }
  int getChipCores() { return 2; }
};
extern MockESP ESP;

// ---------------- FreeRTOS ----------------
struct MockTask {
  std::mutex m;
  std::condition_variable cv;
  uint32_t notes = 0;
};
typedef MockTask *TaskHandle_t;
typedef void (*TaskFunction_t)(void *);
int xTaskCreatePinnedToCore(TaskFunction_t fn, const char *, uint32_t, void *arg, int, TaskHandle_t *h, int);
uint32_t ulTaskNotifyTake(int clear, uint32_t wait);
void xTaskNotifyGive(TaskHandle_t t);
