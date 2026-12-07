#pragma once
#include "Arduino.h"
class Preferences {
 public:
  std::map<std::string, std::string> kv;
  bool begin(const char *, bool) { return true; }
  String getString(const char *k, const char *d) { auto it = kv.find(k); return it == kv.end() ? String(d) : String(it->second); }
  size_t putString(const char *k, const String &v) { kv[k] = v.s; return v.s.size(); }
};
