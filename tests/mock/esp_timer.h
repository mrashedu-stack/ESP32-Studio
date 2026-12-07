#pragma once
#include <cstdint>
typedef void (*esp_timer_cb_t)(void *);
struct esp_timer_create_args_t {
  esp_timer_cb_t callback;
  void *arg;
  int dispatch_method;
  const char *name;
  bool skip_unhandled_events;
};
struct MockTimer;
typedef MockTimer *esp_timer_handle_t;
int esp_timer_create(const esp_timer_create_args_t *a, esp_timer_handle_t *h);
int esp_timer_start_periodic(esp_timer_handle_t h, uint64_t period);
int esp_timer_stop(esp_timer_handle_t h);
int64_t esp_timer_get_time();
