#pragma once

#include <stdint.h>

// Display only. Neither the code nor a reusable credential is sent to the AP client.
class ResetConfirmation {
  uint32_t code_ = 0, issued_ = 0;
  uint8_t remaining_ = 0;
public:
  bool active(uint32_t now) const {
    return remaining_ && uint32_t(now - issued_) < 60000;
  }
  uint32_t begin(uint32_t now, uint32_t random) {
    if (!active(now)) {
      code_ = 10000000 + random % 90000000;
      issued_ = now;
      remaining_ = 5;
    }
    return code_;
  }
  bool consume(uint32_t now, const char* input) {
    if (!active(now)) return false;
    --remaining_;
    uint32_t value = 0;
    for (int i = 0; i < 8; ++i) {
      if (input[i] < '0' || input[i] > '9') return false;
      value = value * 10 + input[i] - '0';
    }
    if (input[8] || value != code_) return false;
    remaining_ = 0;
    return true;
  }
};
