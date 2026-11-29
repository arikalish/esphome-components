#pragma once

#include "esphome/core/defines.h"

#ifdef USE_SWITCH
#include "esphome/core/component.h"
#include "esphome/components/switch/switch.h"
#include "ups_hid.h"

namespace esphome {
namespace ups_hid {

// State represents the desired setting, not confirmation from the UPS.
class UpsBeeperSwitch : public switch_::Switch, public Component {
 public:
  void set_parent(UpsHidComponent *parent) { parent_ = parent; }
  void setup() override;
  void dump_config() override;
  bool has_wanted() const { return has_wanted_; }
  void set_wanted(bool enabled);

 protected:
  void write_state(bool state) override;
  UpsHidComponent *parent_{nullptr};
  bool has_wanted_{false};
};

}  // namespace ups_hid
}  // namespace esphome
#endif  // USE_SWITCH
