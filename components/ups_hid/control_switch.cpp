#include "control_switch.h"

#ifdef USE_SWITCH
#include "esphome/core/log.h"

namespace esphome {
namespace ups_hid {

static const char *const TAG_SWITCH = "ups_hid.switch";

void UpsBeeperSwitch::setup() {
  auto initial = this->get_initial_state_with_restore_mode();
  if (initial.has_value()) {
    this->set_wanted(*initial);
  }
}

void UpsBeeperSwitch::dump_config() { LOG_SWITCH("", "UPS Beeper Switch", this); }

void UpsBeeperSwitch::set_wanted(bool enabled) {
  this->has_wanted_ = true;
  this->publish_state(enabled);
}

void UpsBeeperSwitch::write_state(bool state) {
  if (this->parent_ == nullptr) {
    this->set_wanted(state);
    ESP_LOGW(TAG_SWITCH, "Desired beeper setting saved, but no parent UPS HID component is set");
    return;
  }
  const bool applied = state ? this->parent_->beeper_enable() : this->parent_->beeper_disable();
  if (!applied) {
    ESP_LOGW(TAG_SWITCH, "Desired beeper setting saved but not applied; waiting for a connected UPS and valid readback");
  }
}

}  // namespace ups_hid
}  // namespace esphome
#endif  // USE_SWITCH
